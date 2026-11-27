#!/opt/homebrew/bin/python3
# -*- coding: utf-8 -*-
"""
云店 & 鸿蒙自动周报生成脚本

功能：
1. 自动扫描本地云店与鸿蒙主仓库最近一周的 Git 提交（自动去重 worktree、排除 merge/stash）。
2. 通过 Confluence REST API（PAT Bearer Auth）读取百联 Wiki 指定页面及最近迭代任务清单。
3. 将 Git 提交与 Wiki 任务交叉对照，生成「一、本周已完成工作内容」「二、下周计划工作内容」两块周报。
4. 支持命令行随时执行与 macOS launchd 每周四中午定时执行（保存 Markdown + 桌面通知）。
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import getpass
import hashlib
import html
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple


def _detect_local_git_identity() -> Tuple[List[str], List[str]]:
    authors: List[str] = []
    owners: List[str] = []
    for key in ("user.name", "user.email"):
        try:
            out = subprocess.check_output(
                ["git", "config", "--global", key],
                stderr=subprocess.DEVNULL,
                text=True,
                timeout=1.5,
            ).strip()
            if out and out not in authors:
                authors.append(out)
            if key == "user.name" and out and out not in owners:
                owners.append(out)
        except Exception:
            pass
    sys_user = os.environ.get("USER", "").strip()
    if not authors and sys_user:
        authors.append(sys_user)
    if not owners and sys_user:
        owners.append(sys_user)
    return authors, owners


DEFAULT_CONFIG_PATH = Path.home() / ".config" / "weekly-report" / "config.env"
LOCAL_PROGRESS_PATH = Path.home() / ".config" / "weekly-report" / "local_progress.json"
STATE_CACHE_PATH = Path.home() / ".config" / "weekly-report" / "state_cache.json"
DEFAULT_WORKSPACE = Path.home() / "projects"
DEFAULT_REPORT_DIR = (
    DEFAULT_WORKSPACE / "weekly-report" / "reports"
    if (DEFAULT_WORKSPACE / "weekly-report").exists()
    else (Path.home() / "Documents" / "SprintBar-Reports")
)
DEFAULT_REPOS = [
    "04_CloudStore_android_http",
    "04_CloudStore_UniApp_http",
    "04_CloudStoreWxApp_http",
    "04_CloudStoreBG_WxApp",
    "ibailian_harmony",
]
DEFAULT_AUTHORS, DEFAULT_OWNER_KEYWORDS = _detect_local_git_identity()
DEFAULT_WIKI_BASE_URL = "https://wiki.ibl.cn"
DEFAULT_WIKI_PAGE_ID = "118637921"

REPO_PLATFORM_MAP = {
    "04_CloudStore_android_http": "Android",
    "04_CloudStore_UniApp_http": "UniApp",
    "04_CloudStoreWxApp_http": "微信小程序",
    "04_CloudStoreBG_WxApp": "导购小程序",
    "ibailian_harmony": "鸿蒙",
}

# 兼容 BLYD-35984、BYT-117120 等团队常见 Jira 工单号（至少 2 位字母前缀 + 3 位以上数字，避免误匹配版本号）
TICKET_RE = re.compile(r"\b([A-Z]{2,8}-\d{3,})\b", re.IGNORECASE)
# 匹配团队统一提交格式：<工单号>-<需求名称>-<改动说明>
COMMIT_STRUCT_RE = re.compile(
    r"^([A-Z]{2,8}-\d{3,})\s*[-–—_:：]\s*([^-–—]+?)(?:\s*[-–—]\s*(.+))?$",
    re.IGNORECASE,
)
PLATFORM_TAG_RE = re.compile(r"^[【\[]([^】\]]+)[】\]]\s*")

DONE_STATUS_WORDS = (
    "已完成",
    "完成",
    "已提测",
    "提测完成",
    "已上线",
    "已发版",
    "已发布",
    "待上线",
    "待发布",
    "已关闭",
    "已解决",
    "测试通过",
    "验收通过",
    "已验收",
    "已合并",
    "done",
    "closed",
    "resolved",
    "finished",
    "100%",
    "✅",
)
IN_PROGRESS_STATUS_WORDS = (
    "开发中",
    "进行中",
    "联调中",
    "自测中",
    "测试中",
    "回归中",
    "修复中",
    "跟进中",
    "处理中",
    "评审中",
    "联调",
    "in progress",
    "wip",
    "testing",
)
TODO_STATUS_WORDS = (
    "未开始",
    "待开发",
    "待启动",
    "排期中",
    "待排期",
    "计划中",
    "待评审",
    "待确认",
    "待处理",
    "未完成",
    "延期",
    "挂起",
    "下期",
    "todo",
    "to do",
    "open",
    "pending",
    "planned",
)


@dataclass
class Config:
    wiki_base_url: str = DEFAULT_WIKI_BASE_URL
    wiki_page_id: str = DEFAULT_WIKI_PAGE_ID
    wiki_pat: str = ""
    wiki_username: str = ""
    wiki_password: str = ""
    wiki_cookie: str = ""
    wiki_ssl_verify: bool = True
    wiki_no_proxy: bool = False
    wiki_owner_keywords: List[str] = field(default_factory=lambda: list(DEFAULT_OWNER_KEYWORDS))
    wiki_recent_iterations: int = 2
    workspace_dir: Path = DEFAULT_WORKSPACE
    git_repos: List[str] = field(default_factory=lambda: list(DEFAULT_REPOS))
    git_authors: List[str] = field(default_factory=lambda: list(DEFAULT_AUTHORS))
    report_days: int = 7
    report_dir: Path = DEFAULT_REPORT_DIR
    notify_on_schedule: bool = True


@dataclass
class GitCommit:
    repo_name: str
    platform: str
    commit_hash: str
    date: str
    author_name: str
    author_email: str
    refs: str
    subject: str
    ticket_id: str = ""
    feature_name: str = ""
    detail: str = ""


@dataclass
class WorkGroup:
    key: str
    ticket_id: str
    title: str
    platforms: List[str] = field(default_factory=list)
    details: List[str] = field(default_factory=list)
    branches: List[str] = field(default_factory=list)
    commits: List[GitCommit] = field(default_factory=list)
    latest_date: str = ""


@dataclass
class WikiTask:
    title: str
    task_id: str = ""
    page_id: str = ""
    page_url: str = ""
    ticket_id: str = ""
    group_title: str = ""
    subtask_title: str = ""
    raw_subtask: str = ""
    effort_days: str = ""
    branch: str = ""
    status: str = ""
    status_category: str = "unknown"  # done / in_progress / todo / unknown
    done_date: Optional[dt.date] = None
    done_date_raw: str = ""
    iteration_label: str = ""
    iteration_date: Optional[dt.date] = None
    qa_date: Optional[dt.date] = None
    qa_estimated: bool = False
    owner_matched: bool = False
    platform_hint: str = ""
    note: str = ""
    banner_raw: str = ""
    related_links: List[Dict[str, object]] = field(default_factory=list)
    source_page: str = ""
    raw_row: str = ""


@dataclass
class WikiFetchResult:
    ok: bool
    page_title: str = ""
    tasks: List[WikiTask] = field(default_factory=list)
    selected_iterations: List[str] = field(default_factory=list)
    pages_scanned: List[str] = field(default_factory=list)
    debug_tables: List[Dict[str, object]] = field(default_factory=list)
    error: str = ""


def sanitize_secret(value: str) -> str:
    if not value:
        return ""
    # 剥离终端 bracketed paste 转义序列（如 \x1b[200~）与不可见控制字符，避免 HTTP 400
    cleaned = re.sub(r"\x1b\[[0-9;]*[a-zA-Z~]", "", value)
    cleaned = "".join(ch for ch in cleaned if 32 < ord(ch) < 127)
    return cleaned.strip()


def parse_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    v = value.strip().lower()
    if v in ("1", "true", "yes", "y", "on"):
        return True
    if v in ("0", "false", "no", "n", "off"):
        return False
    return default


def parse_csv(value: str) -> List[str]:
    if not value:
        return []
    return [item.strip() for item in re.split(r"[,，、\n]+", value) if item.strip()]


def load_env_file(path: Path) -> Dict[str, str]:
    values: Dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        values[key] = val
    return values


def load_config(config_path: Path) -> Config:
    file_env = load_env_file(config_path)

    def get(key: str, default: str = "") -> str:
        # 环境变量优先，便于临时调试覆盖本地配置文件
        if key in os.environ and os.environ[key] != "":
            return os.environ[key]
        return file_env.get(key, default)

    cfg = Config()
    cfg.wiki_base_url = get("WIKI_BASE_URL", DEFAULT_WIKI_BASE_URL).rstrip("/")
    cfg.wiki_page_id = get("WIKI_PAGE_ID", DEFAULT_WIKI_PAGE_ID).strip()
    cfg.wiki_pat = sanitize_secret(get("WIKI_PAT", ""))
    cfg.wiki_username = get("WIKI_USERNAME", "").strip()
    cfg.wiki_password = get("WIKI_PASSWORD", "").strip()
    cfg.wiki_cookie = get("WIKI_COOKIE", "").strip()
    cfg.wiki_ssl_verify = parse_bool(get("WIKI_SSL_VERIFY", "true"), True)
    cfg.wiki_no_proxy = parse_bool(get("WIKI_NO_PROXY", "false"), False)
    owner_kw = parse_csv(get("WIKI_OWNER_KEYWORDS", ""))
    if owner_kw:
        cfg.wiki_owner_keywords = owner_kw
    try:
        cfg.wiki_recent_iterations = max(1, int(get("WIKI_RECENT_ITERATIONS", "2")))
    except ValueError:
        cfg.wiki_recent_iterations = 2

    ws = get("WORKSPACE_DIR", str(DEFAULT_WORKSPACE))
    cfg.workspace_dir = Path(os.path.expanduser(ws))
    repos = parse_csv(get("GIT_REPOS", ""))
    if repos:
        cfg.git_repos = repos
    authors = parse_csv(get("GIT_AUTHORS", ""))
    if authors:
        cfg.git_authors = authors
    try:
        cfg.report_days = max(1, int(get("REPORT_DAYS", "7")))
    except ValueError:
        cfg.report_days = 7
    rdir = get("REPORT_DIR", str(DEFAULT_REPORT_DIR))
    cfg.report_dir = Path(os.path.expanduser(rdir))
    cfg.notify_on_schedule = parse_bool(get("NOTIFY_ON_SCHEDULE", "true"), True)
    return cfg


def save_config_kv(config_path: Path, updates: Dict[str, str]) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    lines: List[str] = []
    if config_path.exists():
        lines = config_path.read_text(encoding="utf-8", errors="replace").splitlines()

    remaining = dict(updates)
    new_lines: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in remaining:
            val = remaining.pop(key)
            new_lines.append(f'{key}="{val}"' if (" " in val or "#" in val) else f"{key}={val}")
        else:
            new_lines.append(line)

    for key, val in remaining.items():
        new_lines.append(f'{key}="{val}"' if (" " in val or "#" in val) else f"{key}={val}")

    config_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    # 私有配置文件仅允许当前用户读写，避免泄露 PAT
    os.chmod(config_path, 0o600)


# -------------------- Git 提交采集与归类 --------------------


def resolve_unique_git_repos(workspace_dir: Path, patterns: Sequence[str]) -> List[Path]:
    candidates: List[Path] = []
    for pat in patterns:
        expanded = Path(os.path.expanduser(pat))
        if expanded.is_absolute():
            if expanded.is_dir():
                candidates.append(expanded)
        elif any(ch in pat for ch in "*?[]"):
            candidates.extend(sorted(p for p in workspace_dir.glob(pat) if p.is_dir()))
        else:
            p = workspace_dir / pat
            if p.is_dir():
                candidates.append(p)

    unique_repos: List[Path] = []
    seen_common_dirs = set()
    for repo in candidates:
        if not (repo / ".git").exists():
            continue
        # 多个 worktree 共享同一 git-common-dir，必须去重否则会重复统计提交
        proc = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            capture_output=True,
            text=True,
            check=False,
        )
        common_dir = proc.stdout.strip() if proc.returncode == 0 else str(repo.resolve())
        if common_dir in seen_common_dirs:
            continue
        seen_common_dirs.add(common_dir)
        unique_repos.append(repo)
    return unique_repos


def infer_platform(repo_name: str, subject: str) -> str:
    if repo_name in REPO_PLATFORM_MAP:
        base = REPO_PLATFORM_MAP[repo_name]
    else:
        lower = repo_name.lower()
        if "android" in lower:
            base = "Android"
        elif "uniapp" in lower:
            base = "UniApp"
        elif "harmony" in lower:
            base = "鸿蒙"
        elif "wxapp" in lower:
            base = "小程序"
        else:
            base = repo_name

    # 如果提交信息显式标注端别（如【Android】【鸿蒙】），优先识别但保持与仓库一致
    m = re.search(r"[【\[](Android|鸿蒙|UniApp|小程序|iOS|H5)[】\]]", subject, re.IGNORECASE)
    if m:
        tag = m.group(1)
        if tag.lower() == "android":
            return "Android"
        if tag.lower() == "uniapp":
            return "UniApp"
        return tag
    return base


def parse_commit_subject(subject: str) -> Tuple[str, str, str]:
    clean_subj = subject.strip()
    m = COMMIT_STRUCT_RE.match(clean_subj)
    if m:
        ticket = m.group(1).upper()
        feature = m.group(2).strip()
        detail = (m.group(3) or "").strip()
        detail = PLATFORM_TAG_RE.sub("", detail).strip()
        # 去掉前缀里重复的端名（如 uniapp-xxx）
        detail = re.sub(r"^(?:android|uniapp|harmony|鸿蒙|小程序)\s*[-–—:：]\s*", "", detail, flags=re.IGNORECASE)
        return ticket, feature, detail

    tm = TICKET_RE.search(clean_subj)
    ticket = tm.group(1).upper() if tm else ""
    detail = PLATFORM_TAG_RE.sub("", clean_subj).strip()
    return ticket, detail, ""


def extract_branch_names(refs: str) -> List[str]:
    if not refs:
        return []
    branches: List[str] = []
    for raw in refs.split(","):
        token = raw.strip()
        if not token or "stash" in token or token.startswith("tag:"):
            continue
        if "->" in token:
            token = token.split("->", 1)[1].strip()
        if token.startswith("origin/"):
            token = token[len("origin/") :]
        if token and token != "HEAD" and token not in branches:
            branches.append(token)
    return branches


def collect_git_commits(
    cfg: Config,
    since_dt: dt.datetime,
    until_dt: dt.datetime,
) -> Tuple[List[GitCommit], List[str]]:
    repos = resolve_unique_git_repos(cfg.workspace_dir, cfg.git_repos)
    scanned_names = [r.name for r in repos]
    author_lowers = [a.lower() for a in cfg.git_authors]
    since_str = since_dt.strftime("%Y-%m-%d %H:%M:%S")
    until_str = until_dt.strftime("%Y-%m-%d %H:%M:%S")

    commits: List[GitCommit] = []
    seen_hashes = set()

    for repo in repos:
        cmd = [
            "git",
            "-C",
            str(repo),
            "log",
            "--branches",
            "--remotes",
            "--no-merges",
            "--regexp-ignore-case",
            f"--since={since_str}",
            f"--until={until_str}",
            "--pretty=format:%H%x1f%ad%x1f%an%x1f%ae%x1f%D%x1f%s",
            "--date=short",
        ]
        for author in cfg.git_authors:
            cmd.append(f"--author={author}")

        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            continue

        for line in proc.stdout.splitlines():
            parts = line.split("\x1f")
            if len(parts) < 6:
                continue
            commit_hash, cdate, aname, aemail, refs, subject = parts[:6]
            if commit_hash in seen_hashes:
                continue
            if "refs/stash" in refs or subject.startswith(("WIP on ", "index on ", "Merge ")):
                continue
            # 二次精确过滤作者，防止子串误匹配其他同事
            aname_l = aname.lower()
            aemail_l = aemail.lower()
            if author_lowers and not any(a in aname_l or a in aemail_l for a in author_lowers):
                continue

            seen_hashes.add(commit_hash)
            ticket_id, feature_name, detail = parse_commit_subject(subject)
            platform = infer_platform(repo.name, subject)
            commits.append(
                GitCommit(
                    repo_name=repo.name,
                    platform=platform,
                    commit_hash=commit_hash[:9],
                    date=cdate,
                    author_name=aname,
                    author_email=aemail,
                    refs=refs,
                    subject=subject.strip(),
                    ticket_id=ticket_id,
                    feature_name=feature_name,
                    detail=detail,
                )
            )

    commits.sort(key=lambda c: (c.date, c.ticket_id, c.repo_name), reverse=True)
    return commits, scanned_names


def choose_better_title(current: str, candidate: str) -> str:
    if not current:
        return candidate
    if not candidate:
        return current
    # 过滤掉过于简略的端别占位（如 "uniapp"），优先更完整的中文需求名称
    bad_prefixes = ("uniapp", "android", "harmony", "鸿蒙", "联调")
    cur_score = len(current) - (10 if current.lower() in bad_prefixes else 0) - (4 if "联调" in current else 0)
    cand_score = len(candidate) - (10 if candidate.lower() in bad_prefixes else 0) - (4 if "联调" in candidate else 0)
    return candidate if cand_score > cur_score else current


def normalize_detail_key(text: str) -> str:
    return re.sub(r"[\s\-_，,。.；;、:：()（）【】\[\]]+", "", text).lower()


def aggregate_commits(commits: Sequence[GitCommit]) -> List[WorkGroup]:
    groups: OrderedDict[str, WorkGroup] = OrderedDict()

    for commit in commits:
        key = commit.ticket_id if commit.ticket_id else f"NO_TICKET::{normalize_detail_key(commit.feature_name)[:24]}"
        if key not in groups:
            groups[key] = WorkGroup(
                key=key,
                ticket_id=commit.ticket_id,
                title=commit.feature_name or commit.subject,
                latest_date=commit.date,
            )
        grp = groups[key]
        grp.commits.append(commit)
        grp.title = choose_better_title(grp.title, commit.feature_name)
        if commit.date > grp.latest_date:
            grp.latest_date = commit.date
        if commit.platform and commit.platform not in grp.platforms:
            grp.platforms.append(commit.platform)
        for br in extract_branch_names(commit.refs):
            if br not in grp.branches:
                grp.branches.append(br)

        detail_text = commit.detail.strip()
        if detail_text:
            norm = normalize_detail_key(detail_text)
            existing_norms = {normalize_detail_key(d) for d in grp.details}
            # 去重不同分支 cherry-pick 造成的完全相同提交说明
            if norm and norm not in existing_norms:
                grp.details.append(detail_text)

    result = list(groups.values())
    result.sort(key=lambda g: (g.latest_date, len(g.commits)), reverse=True)
    return result


# -------------------- Confluence Wiki 读取与解析 --------------------


def clean_text(raw: str) -> str:
    text = html.unescape(raw or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text


def extract_date_from_text(text: str, ref_today: dt.date) -> Optional[dt.date]:
    if not text:
        return None
    # 1. 完整年月日：2026-11-24 / 2026/11/24 / 2026.11.24 / 2026年11月24日 / 20261124
    m = re.search(r"(20\d{2})[-/.年](\d{1,2})[-/.月](\d{1,2})日?", text)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass
    m = re.search(r"(?<!\d)(20\d{2})(\d{2})(\d{2})(?!\d)", text)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            pass

    # 2. 月日格式：11.24 / 12-08 / 12月8日（排除像 v8.5.3 的三段版本号）
    m = re.search(r"(?<![\dvV.])(\d{1,2})\s*[./月-]\s*(\d{1,2})日?(?![\d.])", text)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        if 1 <= month <= 12 and 1 <= day <= 31:
            # 处理跨年（如 12 月看次年 1 月迭代，或 1 月看去年 12 月迭代）
            candidates = []
            for year in (ref_today.year - 1, ref_today.year, ref_today.year + 1):
                try:
                    d = dt.date(year, month, day)
                    candidates.append((abs((d - ref_today).days), d))
                except ValueError:
                    continue
            if candidates:
                candidates.sort(key=lambda item: item[0])
                return candidates[0][1]
    return None


def classify_status(status_text: str) -> str:
    if not status_text:
        return "unknown"
    lower = status_text.strip().lower()
    # 先判断明确的待办/进行中，避免“未完成”被“完成”子串误判
    if any(w in lower for w in TODO_STATUS_WORDS):
        return "todo"
    if any(w in lower for w in IN_PROGRESS_STATUS_WORDS):
        return "in_progress"
    if any(w in lower for w in DONE_STATUS_WORDS):
        return "done"
    return "unknown"


class ConfluenceContentParser(HTMLParser):
    """
    轻量纯标准库 Confluence HTML 解析器：
    - 追踪标题层级（h1~h5）以识别所属迭代区块
    - 解析 <table> 并自动展开 rowspan / colspan
    - 解析 Confluence 任务列表（inline-task-list）及常见列表项
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.current_heading: str = ""
        self._in_heading: Optional[str] = None
        self._heading_buf: List[str] = []

        # 表格解析状态（支持嵌套表跳过，仅采集主表）
        self._table_depth: int = 0
        self._current_table_heading: str = ""
        self._current_table_rows: List[List[Tuple[str, int, int, bool, List[Tuple[str, str]]]]] = []
        self._current_row: Optional[List[Tuple[str, int, int, bool, List[Tuple[str, str]]]]] = None
        self._in_cell: bool = False
        self._cell_is_header: bool = False
        self._cell_rowspan: int = 1
        self._cell_colspan: int = 1
        self._cell_buf: List[str] = []
        self._cell_links: List[Tuple[str, str]] = []
        self._in_cell_a_href: Optional[str] = None
        self._cell_a_buf: List[str] = []
        self.tables: List[Tuple[str, List[List[str]]]] = []
        self.table_links: List[List[List[List[Tuple[str, str]]]]] = []

        # 任务列表解析状态（仅收集表格外的独立列表，避免与单元格内列表重复）
        self._ul_stack: List[bool] = []  # 是否为 inline-task-list
        self._in_li: bool = False
        self._li_checked: Optional[bool] = None
        self._li_buf: List[str] = []
        self.list_items: List[Tuple[str, str, Optional[bool]]] = []  # (heading, text, checked)

    def _safe_span(self, value: Optional[str]) -> int:
        if not value:
            return 1
        try:
            n = int(value.strip())
            return max(1, min(n, 30))
        except ValueError:
            return 1

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        t = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if t in ("h1", "h2", "h3", "h4", "h5") and self._table_depth == 0:
            self._in_heading = t
            self._heading_buf = []
            return

        if t == "table":
            self._table_depth += 1
            if self._table_depth == 1:
                self._current_table_heading = self.current_heading
                self._current_table_rows = []
            return

        if self._table_depth == 1:
            if t == "tr":
                self._current_row = []
                return
            if t in ("td", "th") and self._current_row is not None:
                self._in_cell = True
                self._cell_is_header = t == "th"
                self._cell_rowspan = self._safe_span(attr_map.get("rowspan"))
                self._cell_colspan = self._safe_span(attr_map.get("colspan"))
                self._cell_buf = []
                self._cell_links = []
                self._in_cell_a_href = None
                self._cell_a_buf = []
                return
            if self._in_cell:
                if t == "a" and attr_map.get("href"):
                    self._in_cell_a_href = attr_map["href"].strip()
                    self._cell_a_buf = []
                elif t == "br":
                    self._cell_buf.append(" ")
                elif t == "time" and attr_map.get("datetime"):
                    self._cell_buf.append(f" {attr_map['datetime']} ")
                elif t == "input" and attr_map.get("type", "").lower() == "checkbox":
                    self._cell_buf.append(" [已完成] " if "checked" in attr_map else " [未完成] ")
            return

        if self._table_depth == 0:
            if t in ("ul", "ol"):
                cls = attr_map.get("class", "").lower()
                self._ul_stack.append("inline-task-list" in cls)
            elif t == "li":
                self._in_li = True
                self._li_buf = []
                cls = attr_map.get("class", "").lower()
                is_task_list = bool(self._ul_stack and self._ul_stack[-1])
                if is_task_list or "data-inline-task-id" in attr_map:
                    self._li_checked = "checked" in cls
                else:
                    self._li_checked = None
            elif self._in_li and t == "time" and attr_map.get("datetime"):
                self._li_buf.append(f" {attr_map['datetime']} ")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._in_heading == t:
            heading_text = clean_text("".join(self._heading_buf))
            if heading_text:
                self.current_heading = heading_text
            self._in_heading = None
            self._heading_buf = []
            return

        if t == "table":
            if self._table_depth == 1:
                expanded, expanded_links = self._expand_table(self._current_table_rows)
                if expanded:
                    self.tables.append((self._current_table_heading, expanded))
                    self.table_links.append(expanded_links)
                self._current_table_rows = []
            self._table_depth = max(0, self._table_depth - 1)
            return

        if self._table_depth == 1:
            if t == "a" and self._in_cell and self._in_cell_a_href is not None:
                a_text = clean_text("".join(self._cell_a_buf))
                self._cell_links.append((a_text, self._in_cell_a_href))
                self._in_cell_a_href = None
                self._cell_a_buf = []
                return
            if t in ("td", "th") and self._in_cell and self._current_row is not None:
                cell_text = clean_text("".join(self._cell_buf))
                # 兼容单元格内未加 <a> 标签直接粘贴的裸 URL
                known_hrefs = {h for _, h in self._cell_links}
                for raw_u in re.findall(r"https?://[^\s\"'<>）)】]+", cell_text):
                    if raw_u not in known_hrefs:
                        self._cell_links.append(("", raw_u))
                        known_hrefs.add(raw_u)
                self._current_row.append(
                    (cell_text, self._cell_rowspan, self._cell_colspan, self._cell_is_header, list(self._cell_links))
                )
                self._in_cell = False
                self._cell_buf = []
                self._cell_links = []
                self._in_cell_a_href = None
                self._cell_a_buf = []
                return
            if t == "tr" and self._current_row is not None:
                if any(c[0] for c in self._current_row):
                    self._current_table_rows.append(self._current_row)
                self._current_row = None
                return
            if self._in_cell and t in ("p", "div", "li"):
                self._cell_buf.append(" ")
            return

        if self._table_depth == 0:
            if t == "li" and self._in_li:
                text = clean_text("".join(self._li_buf))
                if text:
                    self.list_items.append((self.current_heading, text, self._li_checked))
                self._in_li = False
                self._li_checked = None
                self._li_buf = []
            elif t in ("ul", "ol") and self._ul_stack:
                self._ul_stack.pop()

    def handle_data(self, data: str) -> None:
        if self._in_heading is not None:
            self._heading_buf.append(data)
        elif self._table_depth == 1 and self._in_cell:
            self._cell_buf.append(data)
            if self._in_cell_a_href is not None:
                self._cell_a_buf.append(data)
        elif self._table_depth == 0 and self._in_li:
            self._li_buf.append(data)

    @staticmethod
    def _expand_table(
        raw_rows: List[List[Tuple[str, int, int, bool, List[Tuple[str, str]]]]]
    ) -> Tuple[List[List[str]], List[List[List[Tuple[str, str]]]]]:
        # 展开 rowspan / colspan，同步保留每个单元格内的超链接列表
        grid: List[List[Optional[str]]] = []
        link_grid: List[List[Optional[List[Tuple[str, str]]]]] = []
        for r_idx, row in enumerate(raw_rows):
            while len(grid) <= r_idx:
                grid.append([])
                link_grid.append([])
            c_idx = 0
            for text, rowspan, colspan, _, clinks in row:
                while c_idx < len(grid[r_idx]) and grid[r_idx][c_idx] is not None:
                    c_idx += 1
                for dr in range(rowspan):
                    target_r = r_idx + dr
                    while len(grid) <= target_r:
                        grid.append([])
                        link_grid.append([])
                    while len(grid[target_r]) < c_idx + colspan:
                        grid[target_r].append(None)
                        link_grid[target_r].append(None)
                    for dc in range(colspan):
                        if grid[target_r][c_idx + dc] is None:
                            grid[target_r][c_idx + dc] = text
                            link_grid[target_r][c_idx + dc] = list(clinks)
                c_idx += colspan

        max_cols = max((len(r) for r in grid), default=0)
        text_out = [[cell or "" for cell in (r + [None] * (max_cols - len(r)))] for r in grid]
        links_out = [[cell if cell is not None else [] for cell in (r + [None] * (max_cols - len(r)))] for r in link_grid]
        return text_out, links_out


class ConfluenceClient:
    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        handlers: List[urllib.request.BaseHandler] = []
        if cfg.wiki_no_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        if not cfg.wiki_ssl_verify:
            ctx = ssl._create_unverified_context()
            handlers.append(urllib.request.HTTPSHandler(context=ctx))
        self.opener = urllib.request.build_opener(*handlers)

    def has_credentials(self) -> bool:
        return bool(self.cfg.wiki_pat or (self.cfg.wiki_username and self.cfg.wiki_password) or self.cfg.wiki_cookie)

    def _build_headers(self) -> Dict[str, str]:
        headers = {
            "Accept": "application/json",
            "User-Agent": "weekly-report-cli/1.0",
        }
        if self.cfg.wiki_pat:
            headers["Authorization"] = f"Bearer {self.cfg.wiki_pat}"
        elif self.cfg.wiki_username and self.cfg.wiki_password:
            token = base64.b64encode(f"{self.cfg.wiki_username}:{self.cfg.wiki_password}".encode("utf-8")).decode(
                "ascii"
            )
            headers["Authorization"] = f"Basic {token}"
        if self.cfg.wiki_cookie:
            headers["Cookie"] = self.cfg.wiki_cookie
        return headers

    def _request_json(
        self,
        method: str,
        path_and_query: str,
        payload: Optional[Dict[str, object]] = None,
        retries: int = 2,
    ) -> Dict[str, object]:
        url = f"{self.cfg.wiki_base_url}{path_and_query}"
        headers = self._build_headers()
        data_bytes: Optional[bytes] = None
        if payload is not None:
            data_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        last_url_err: Optional[Exception] = None
        for attempt in range(retries + 1):
            req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
            try:
                with self.opener.open(req, timeout=15) as resp:
                    final_url = resp.geturl()
                    body = resp.read().decode("utf-8", errors="replace")
                    # Confluence 对无效 Cookie 可能 302 到登录页并返回 200 HTML
                    if "login.action" in final_url or body.lstrip().startswith("<"):
                        raise RuntimeError("认证未生效（被重定向到百联 Wiki 登录页），请检查 PAT 或登录凭证。")
                    return json.loads(body)
            except urllib.error.HTTPError as e:
                err_detail = ""
                try:
                    raw_err = e.read().decode("utf-8", errors="replace")
                    parsed = json.loads(raw_err)
                    if isinstance(parsed, dict) and parsed.get("message"):
                        err_detail = f"（{parsed['message']}）"
                except Exception:
                    pass
                if e.code == 400:
                    raise RuntimeError(
                        f"百联 Wiki 返回 HTTP 400{err_detail}，常见原因是 PAT 中混入了空格或终端不可见粘贴字符，请重新运行 `weekly-report --init` 配置。"
                    ) from e
                if e.code in (401, 403):
                    raise RuntimeError(f"百联 Wiki 认证失败（HTTP {e.code}）{err_detail}，请重新生成并配置有效的 PAT。") from e
                if e.code == 404:
                    raise RuntimeError(
                        f"百联 Wiki 返回 HTTP 404{err_detail}（Confluence 在 PAT 无效/过期或无该页面权限时通常会返回 404），请检查 PAT 与页面权限。"
                    ) from e
                if e.code == 409:
                    raise RuntimeError(
                        f"百联 Wiki 版本冲突（HTTP 409）{err_detail}：页面刚被其他人修改，请先刷新再重新同步。"
                    ) from e
                raise RuntimeError(f"请求百联 Wiki 失败（HTTP {e.code}）：{e.reason}{err_detail}") from e
            except (urllib.error.URLError, ssl.SSLError, TimeoutError, ConnectionError) as e:
                last_url_err = e
                # 写请求不盲目重试，避免并发重复提交；GET 遇到代理/SSL 瞬断自动短延迟重试
                if method == "GET" and attempt < retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                reason = getattr(e, "reason", str(e))
                hint = "如使用内网直连受代理影响，可在配置文件中设置 WIKI_NO_PROXY=true"
                raise RuntimeError(f"无法连接百联 Wiki（{reason}）。{hint}") from e

        raise RuntimeError(f"无法连接百联 Wiki（{last_url_err}）。")

    def get_json(self, path_and_query: str) -> Dict[str, object]:
        return self._request_json("GET", path_and_query, retries=2)

    def put_json(self, path_and_query: str, payload: Dict[str, object]) -> Dict[str, object]:
        return self._request_json("PUT", path_and_query, payload=payload, retries=0)

    def fetch_page(self, page_id: str, with_body: bool = True) -> Dict[str, object]:
        expand = "body.view,body.storage,version,space,ancestors" if with_body else "version,space,ancestors"
        return self.get_json(f"/rest/api/content/{page_id}?expand={expand}")

    def fetch_child_pages(
        self,
        page_id: str,
        with_body: bool = True,
        max_pages: int = 100,
    ) -> List[Dict[str, object]]:
        results: List[Dict[str, object]] = []
        start = 0
        limit = 50
        expand = "body.view,body.storage,version" if with_body else "version"
        while len(results) < max_pages:
            data = self.get_json(
                f"/rest/api/content/{page_id}/child/page?limit={limit}&start={start}&expand={expand}"
            )
            batch = data.get("results", [])
            if not isinstance(batch, list) or not batch:
                break
            results.extend(batch)
            if len(batch) < limit:
                break
            start += limit
        return results[:max_pages]


def find_header_row_index(rows: List[List[str]]) -> int:
    header_hints = ("需求", "任务", "标题", "内容", "功能", "事项", "工单", "编号", "负责人", "开发", "状态", "进度", "迭代", "排期")
    best_idx = 0
    best_score = -1
    for idx, row in enumerate(rows[:3]):
        joined = " ".join(row)
        score = sum(1 for h in header_hints if h in joined)
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx if best_score >= 2 else 0


def map_columns(headers: Sequence[str]) -> Dict[str, List[int]]:
    mapping: Dict[str, List[int]] = {
        "ticket": [],
        "title": [],
        "owner": [],
        "effort": [],
        "done_date": [],
        "status": [],
        "iteration": [],
        "branch": [],
        "note": [],
    }
    for idx, raw_h in enumerate(headers):
        h = raw_h.strip().lower()
        if not h:
            continue
        if any(k in h for k in ("工单", "单号", "jira", "blyd", "需求id", "编号", "任务id")):
            mapping["ticket"].append(idx)
        if any(k in h for k in ("需求", "任务", "标题", "功能", "事项", "工作内容", "内容", "模块", "描述", "项目")):
            # 排除“需求id”或“需求状态”被误判为主标题
            if not any(ex in h for ex in ("id", "编号", "状态", "进度", "负责人", "排期", "时间", "日期")):
                mapping["title"].append(idx)
        if any(
            k in h
            for k in (
                "负责人",
                "开发",
                "经办",
                "执行",
                "人员",
                "owner",
                "android",
                "安卓",
                "客户端",
                "鸿蒙",
                "harmony",
                "uniapp",
                "小程序",
                "前端",
                "端侧",
            )
        ):
            mapping["owner"].append(idx)
        if any(k in h for k in ("工时", "人日", "effort")):
            mapping["effort"].append(idx)
        if any(k in h for k in ("完成日期", "完成时间", "自测")):
            mapping["done_date"].append(idx)
        elif any(k in h for k in ("状态", "进度", "阶段", "完成情况", "提测", "上线情况", "结果", "status")):
            mapping["status"].append(idx)
        elif any(k in h for k in ("迭代", "版本", "上线时间", "发版", "排期", "计划时间", "提测时间", "截止", "日期", "sprint")):
            mapping["iteration"].append(idx)
        if "分支" in h or "branch" in h:
            mapping["branch"].append(idx)
        if any(k in h for k in ("备注", "说明", "风险", "链接", "文档", "remark", "note")):
            mapping["note"].append(idx)
    return mapping


def parse_banner_row(banner_text: str) -> Tuple[str, str]:
    """
    解析百联 Wiki 迭代任务表的需求分组 Banner 行，例如：
    '【C端】确认订单展示充值优惠 - BLYD-35977 - 4.7人日' -> ('BLYD-35977', '确认订单展示充值优惠')
    """
    text = banner_text.strip()
    tm = TICKET_RE.search(text)
    ticket_id = tm.group(1).upper() if tm else ""
    # 去掉工单号、人日后缀及前导【端别/分类】标签，保留干净的正式需求名
    clean = re.sub(r"\s*[-–—]\s*\d+(?:\.\d+)?\s*人日.*$", "", text)
    if ticket_id:
        clean = re.sub(rf"\s*[-–—:：]?\s*{re.escape(ticket_id)}\s*", " ", clean, flags=re.IGNORECASE)
    clean = re.sub(r"^(?:[【\[][^】\]]+[】\]]\s*)+", "", clean).strip(" -–—:：")
    return ticket_id, (clean or text)


def merge_uniapp_platforms(platforms: Sequence[str]) -> List[str]:
    """
    H5 与支付宝小程序同属 UniApp 项目，同一行中同时出现时合并为单个勾选项，
    避免把同一个 UniApp 任务拆成两条子条目。
    """
    items = [str(p).strip() for p in platforms if str(p).strip()]
    if "H5" in items and "支付宝小程序" in items:
        merged: List[str] = []
        uniapp_added = False
        for p in items:
            if p in ("H5", "支付宝小程序"):
                if not uniapp_added:
                    merged.append("H5&支付宝小程序")
                    uniapp_added = True
            elif p not in merged:
                merged.append(p)
        return merged
    return items


def extract_platforms_and_clean_subtask(text: str) -> Tuple[List[str], str]:
    raw = text.strip()
    platforms: List[str] = []
    m = PLATFORM_TAG_RE.match(raw)
    if m:
        tag_content = m.group(1).strip()
        clean = raw[m.end() :].strip()
        for part in re.split(r"[/、,&＆+]+", tag_content):
            p = part.strip()
            low = p.lower()
            if not p:
                continue
            if low in ("android", "安卓"):
                norm = "Android"
            elif low in ("harmonyos", "harmony", "鸿蒙"):
                norm = "鸿蒙"
            elif low in ("uniapp", "uni-app"):
                norm = "UniApp"
            elif low in ("h5",):
                norm = "H5"
            elif "支付宝" in p:
                norm = "支付宝小程序"
            elif "微信" in p:
                norm = "微信小程序"
            elif low in ("ios",):
                norm = "iOS"
            else:
                norm = p
            if norm not in platforms:
                platforms.append(norm)
        return merge_uniapp_platforms(platforms), clean or raw
    return platforms, raw


def is_banner_row(row: Sequence[str]) -> Optional[str]:
    # 全行合并（colspan 铺满整行）展开后所有非空单元格值完全一致，作为需求分组 Banner 行
    non_empty = [c.strip() for c in row if c and c.strip()]
    if len(row) >= 3 and len(non_empty) >= 2 and len(set(non_empty)) == 1:
        return non_empty[0]
    return None


def infer_platform_from_col_name(col_name: str) -> str:
    low = col_name.lower()
    if "android" in low or "安卓" in low:
        return "Android"
    if "鸿蒙" in low or "harmony" in low:
        return "鸿蒙"
    if "uniapp" in low or "uni-app" in low:
        return "UniApp"
    if "小程序" in low or "wx" in low:
        return "小程序"
    if "前端" in low or "h5" in low:
        return "前端"
    return ""


def make_task_id(page_id: str, raw_subtask: str, seen_counts: Dict[str, int]) -> str:
    base_key = f"{page_id}::{normalize_detail_key(raw_subtask)}"
    digest = hashlib.sha1(base_key.encode("utf-8")).hexdigest()[:12]
    count = seen_counts.get(digest, 0) + 1
    seen_counts[digest] = count
    return digest if count == 1 else f"{digest}_{count}"


# 2026-2027 年中国法定节假日（用于计算剔除周末、节假日及提测日当天的剩余开发天数）
CN_HOLIDAYS: set[dt.date] = {
    # 2026 元旦
    dt.date(2026, 1, 1), dt.date(2026, 1, 2), dt.date(2026, 1, 3),
    # 2026 春节
    dt.date(2026, 2, 15), dt.date(2026, 2, 16), dt.date(2026, 2, 17), dt.date(2026, 2, 18),
    dt.date(2026, 2, 19), dt.date(2026, 2, 20), dt.date(2026, 2, 21), dt.date(2026, 2, 22),
    dt.date(2026, 2, 23),
    # 2026 清明
    dt.date(2026, 4, 4), dt.date(2026, 4, 5), dt.date(2026, 4, 6),
    # 2026 劳动节
    dt.date(2026, 5, 1), dt.date(2026, 5, 2), dt.date(2026, 5, 3), dt.date(2026, 5, 4),
    dt.date(2026, 5, 5),
    # 2026 端午
    dt.date(2026, 6, 19), dt.date(2026, 6, 20), dt.date(2026, 6, 21),
    # 2026 中秋
    dt.date(2026, 9, 25), dt.date(2026, 9, 26), dt.date(2026, 9, 27),
    # 2026 国庆
    dt.date(2026, 10, 1), dt.date(2026, 10, 2), dt.date(2026, 10, 3), dt.date(2026, 10, 4),
    dt.date(2026, 10, 5), dt.date(2026, 10, 6), dt.date(2026, 10, 7),
    # 2027 元旦
    dt.date(2027, 1, 1), dt.date(2027, 1, 2), dt.date(2027, 1, 3),
}

CN_MAKEUP_WORKDAYS: set[dt.date] = {
    dt.date(2026, 1, 4),
    dt.date(2026, 2, 14), dt.date(2026, 2, 28),
    dt.date(2026, 5, 9),
    dt.date(2026, 9, 20), dt.date(2026, 10, 10),
}


def is_cn_workday(d: dt.date) -> bool:
    if d in CN_MAKEUP_WORKDAYS:
        return True
    if d in CN_HOLIDAYS:
        return False
    return d.weekday() < 5


def count_dev_days_until_qa(qa_date: Optional[dt.date], ref_today: dt.date) -> Optional[int]:
    """
    计算从今天到提测日前一天（不含周末、法定节假日及提测日当天）的剩余开发工作日天数。
    """
    if qa_date is None:
        return None
    if qa_date <= ref_today:
        return 0
    cur = ref_today
    count = 0
    while cur < qa_date:
        if is_cn_workday(cur):
            count += 1
        cur += dt.timedelta(days=1)
    return count


def estimate_qa_date(release_date: dt.date) -> dt.date:
    """
    发版日往前推 7 个工作日左右的周二或周三作为默认提测日。
    """
    cur = release_date
    workdays = 0
    while workdays < 7:
        cur -= dt.timedelta(days=1)
        if cur.weekday() < 5:
            workdays += 1
    for delta in (0, -1, 1, -2, 2, -3, 3):
        cand = cur + dt.timedelta(days=delta)
        if cand.weekday() in (1, 2) and cand < release_date:
            return cand
    return cur


def resolve_qa_date(
    release_date: Optional[dt.date],
    explicit_qa_date: Optional[dt.date],
    ref_today: dt.date,
) -> Tuple[Optional[dt.date], bool]:
    """
    优先使用文档中明确且合理的提测日期；若缺失或明显异常（如已过期、等于或晚于发版日、
    或早于发版日超过 20 天），则按发版日前推约 7 个工作日的周二/周三推算。
    """
    if release_date is None:
        return explicit_qa_date, False
    if explicit_qa_date is not None:
        is_same_or_after_release = explicit_qa_date >= release_date
        is_too_early = (release_date - explicit_qa_date).days > 20
        is_expired_for_future_release = release_date > ref_today and explicit_qa_date < ref_today
        if not is_same_or_after_release and not is_too_early and not is_expired_for_future_release:
            return explicit_qa_date, False
    return estimate_qa_date(release_date), True


def extract_qa_date_from_html(
    html_body: str,
    release_date: Optional[dt.date],
    ref_today: dt.date,
) -> Tuple[Optional[dt.date], bool]:
    non_table_html = re.sub(r"<table[\s\S]*?</table>", " ", html_body, flags=re.IGNORECASE)
    plain = clean_text(re.sub(r"<[^>]+>", " ", non_table_html))
    explicit: Optional[dt.date] = None
    m = re.search(
        r"(?:计划)?提测(?:日期|时间|日)\s*[:：]?\s*([0-9]{4}[-./年][0-9]{1,2}[-./月][0-9]{1,2}日?|[0-9]{1,2}[-./月][0-9]{1,2}日?)",
        plain,
    )
    if m:
        explicit = extract_date_from_text(m.group(1), release_date or ref_today)
    return resolve_qa_date(release_date, explicit, ref_today)


def _normalize_wiki_link_url(href: str, wiki_base_url: str) -> str:
    u = html.unescape((href or "").strip())
    if not u or u.startswith(("#", "javascript:", "mailto:")):
        return ""
    # 过滤 Confluence @用户 个人资料页链接，避免误识别为需求文档
    if "/display/~" in u or "userprofile.action" in u:
        return ""
    base = wiki_base_url.rstrip("/")
    if u.startswith("/"):
        u = f"{base}{u}"
    # 修正部分历史页面手误写出的嵌套域名，如 https://wiki.ibl.cn/jira.ibl.cn/browse/BLYD-xxx
    u = re.sub(r"^https?://[^/]+/(jira\.ibl\.cn/)", r"https://\1", u, flags=re.IGNORECASE)
    return u


def _classify_related_link(url: str, anchor_text: str, from_wiki: bool = True) -> Dict[str, object]:
    low_u = url.lower()
    low_t = (anchor_text or "").lower()
    combined = f"{low_t} {low_u}"

    if any(k in combined for k in ("prd", "需求文档", "产品文档", "axure", "modao", "墨刀", "原型")):
        kind, label = "prd", "PRD 文档"
    elif any(k in combined for k in ("lanhu", "figma", "mastergo", "codesign", "蓝湖", "设计稿", "ui稿", "视觉")):
        kind, label = "design", "UI 设计稿"
    elif "jira." in low_u or "/browse/" in low_u:
        kind, label = "jira", "Jira 需求单"
    elif "wiki." in low_u or "/pages/" in low_u or any(k in low_t for k in ("方案", "接口", "技术", "文档")):
        kind, label = "wiki", "Wiki 文档"
    else:
        kind, label = "link", "相关链接"

    display_title = clean_text(anchor_text)
    if not display_title or display_title.startswith("http"):
        # 从 URL 提取简短可读标识
        m_ticket = TICKET_RE.search(url)
        if kind == "jira" and m_ticket:
            display_title = m_ticket.group(1).upper()
        else:
            parsed = urllib.parse.urlparse(url)
            display_title = parsed.netloc + (parsed.path[:28] if parsed.path and parsed.path != "/" else "")

    return {
        "label": label,
        "title": display_title,
        "url": url,
        "kind": kind,
        "from_wiki": from_wiki,
    }


def _extract_non_table_doc_links(
    html_body: str, wiki_base_url: str
) -> Tuple[Dict[str, List[Tuple[str, str]]], Dict[str, List[Tuple[str, str]]]]:
    """
    扫描页面非表格区域（如顶部的「承接清单」段落），按工单号和需求标题归集关联超链接（如 PRD / Jira / 蓝湖）。
    """
    by_ticket: Dict[str, List[Tuple[str, str]]] = {}
    by_title: Dict[str, List[Tuple[str, str]]] = {}
    non_tbl = re.sub(r"<table[\s\S]*?</table>", "\n", html_body, flags=re.IGNORECASE)
    # 按换行块标签拆分为独立逻辑行
    segments = re.split(r"<br\b[^>]*/?>|</p>|</div>|</li>|</h[1-6]>", non_tbl, flags=re.IGNORECASE)
    for seg in segments:
        a_matches = re.findall(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>([\s\S]*?)</a>', seg, flags=re.IGNORECASE)
        plain_seg = clean_text(html.unescape(re.sub(r"<[^>]+>", " ", seg)))
        raw_urls = re.findall(r"https?://[^\s\"'<>）)】]+", plain_seg)
        if not a_matches and not raw_urls:
            continue

        seg_links: List[Tuple[str, str]] = []
        seen_u: set[str] = set()
        for href, inner in a_matches:
            norm_u = _normalize_wiki_link_url(href, wiki_base_url)
            if norm_u and norm_u not in seen_u:
                txt = clean_text(html.unescape(re.sub(r"<[^>]+>", " ", inner)))
                seg_links.append((txt, norm_u))
                seen_u.add(norm_u)
        for ru in raw_urls:
            norm_u = _normalize_wiki_link_url(ru, wiki_base_url)
            if norm_u and norm_u not in seen_u:
                seg_links.append(("", norm_u))
                seen_u.add(norm_u)
        if not seg_links:
            continue

        for tm in TICKET_RE.finditer(plain_seg):
            tk = tm.group(1).upper()
            by_ticket.setdefault(tk, []).extend(seg_links)
        _, parsed_title = parse_banner_row(plain_seg)
        norm_t = normalize_detail_key(parsed_title)
        if norm_t and len(norm_t) >= 3:
            by_title.setdefault(norm_t, []).extend(seg_links)
    return by_ticket, by_title


def _infer_jira_base_url(wiki_base_url: str) -> str:
    parsed = urllib.parse.urlparse(wiki_base_url)
    host = parsed.netloc.lower()
    if host.startswith("wiki."):
        return f"{parsed.scheme or 'https'}://jira.{host[5:]}"
    return ""


def parse_tasks_from_page(
    page: Dict[str, object],
    owner_keywords: Sequence[str],
    known_tickets: set[str],
    ref_today: dt.date,
    wiki_base_url: str = DEFAULT_WIKI_BASE_URL,
) -> Tuple[List[WikiTask], List[Dict[str, object]]]:
    page_id = str(page.get("id", "")).strip()
    page_title = str(page.get("title", "")).strip()
    page_url = f"{wiki_base_url.rstrip('/')}/pages/viewpage.action?pageId={page_id}" if page_id else ""
    body = page.get("body", {})
    html_body = ""
    if isinstance(body, dict):
        # 优先使用 body.view：Confluence 已把 @用户 渲染成真实中文名，把状态宏渲染成文本
        view_val = (body.get("view") or {}).get("value", "") if isinstance(body.get("view"), dict) else ""
        storage_val = (body.get("storage") or {}).get("value", "") if isinstance(body.get("storage"), dict) else ""
        html_body = str(view_val or storage_val or "")

    version_when = ""
    ver = page.get("version")
    if isinstance(ver, dict):
        version_when = str(ver.get("when", ""))[:10]
    page_date = extract_date_from_text(page_title, ref_today) or extract_date_from_text(version_when, ref_today)
    page_qa_date, page_qa_estimated = extract_qa_date_from_html(html_body, page_date, ref_today)

    parser = ConfluenceContentParser()
    parser.feed(html_body)
    doc_links_by_ticket, doc_links_by_title = _extract_non_table_doc_links(html_body, wiki_base_url)
    jira_base = _infer_jira_base_url(wiki_base_url)

    owner_lowers = [k.lower() for k in owner_keywords]
    tasks: List[WikiTask] = []
    debug_tables: List[Dict[str, object]] = []
    seen_task_ids: Dict[str, int] = {}

    for tbl_idx, (section_heading, rows) in enumerate(parser.tables):
        if len(rows) < 2:
            continue
        tbl_link_rows = parser.table_links[tbl_idx] if tbl_idx < len(parser.table_links) else []
        header_idx = find_header_row_index(rows)
        headers = rows[header_idx]
        col_map = map_columns(headers)
        iter_label = section_heading or page_title
        section_date = extract_date_from_text(section_heading, ref_today) or page_date

        matched_in_table = 0
        current_banner_ticket = ""
        current_banner_title = ""
        current_banner_raw = ""
        current_banner_links: List[Tuple[str, str]] = []
        has_done_date_col = bool(col_map["done_date"])

        for rel_r_idx, row in enumerate(rows[header_idx + 1 :]):
            actual_r_idx = header_idx + 1 + rel_r_idx
            row_cell_links = tbl_link_rows[actual_r_idx] if actual_r_idx < len(tbl_link_rows) else []
            flat_row_links: List[Tuple[str, str]] = []
            for cl in row_cell_links:
                flat_row_links.extend(cl)

            banner_text = is_banner_row(row)
            if banner_text is not None:
                current_banner_raw = banner_text.strip()
                current_banner_ticket, current_banner_title = parse_banner_row(banner_text)
                current_banner_links = list(flat_row_links)
                continue

            row_joined = " ".join(c for c in row if c)
            if not row_joined:
                continue

            row_lower = row_joined.lower()
            owner_hit = any(kw in row_lower for kw in owner_lowers)
            ticket_match = TICKET_RE.search(row_joined)
            row_ticket = ticket_match.group(1).upper() if ticket_match else ""
            ticket_id = row_ticket or current_banner_ticket
            # 仅在未命中姓名但属于本周 Git 工单时按工单关联；如果明确写了其他开发人姓名，不误归为本人任务
            owner_col_text = " ".join(row[i].strip() for i in col_map["owner"] if i < len(row) and row[i].strip())
            ticket_hit = bool(ticket_id and ticket_id in known_tickets and (owner_hit or not owner_col_text))

            if not owner_hit and not ticket_hit:
                continue

            # 推断命中的端别列（跨端迭代排期表通常会按 Android/鸿蒙/小程序 分列）
            platform_hints: List[str] = []
            for idx, cell in enumerate(row):
                if cell and any(kw in cell.lower() for kw in owner_lowers) and idx < len(headers):
                    ph = infer_platform_from_col_name(headers[idx])
                    if ph and ph not in platform_hints:
                        platform_hints.append(ph)

            def pick_first(col_key: str) -> str:
                for c_idx in col_map[col_key]:
                    if c_idx < len(row) and row[c_idx].strip():
                        return row[c_idx].strip()
                return ""

            raw_subtask = pick_first("title")
            if not raw_subtask:
                candidates = []
                for idx, cell in enumerate(row):
                    c = cell.strip()
                    if not c or len(c) < 2:
                        continue
                    if idx in col_map["status"] or idx in col_map["iteration"] or idx in col_map["done_date"]:
                        continue
                    if c.lower() in owner_lowers:
                        continue
                    candidates.append(c)
                raw_subtask = max(candidates, key=len) if candidates else row_joined[:60]

            sub_platforms, clean_subtask = extract_platforms_and_clean_subtask(raw_subtask)
            for sp in sub_platforms:
                if sp not in platform_hints:
                    platform_hints.append(sp)

            if not ticket_id:
                t_col = pick_first("ticket")
                tm = TICKET_RE.search(t_col)
                if tm:
                    ticket_id = tm.group(1).upper()

            # 优先根据“完成日期（自测过）”列判定完成状态与完成日期
            done_date: Optional[dt.date] = None
            done_date_raw = ""
            status = ""
            status_cat = "unknown"
            if has_done_date_col:
                done_date_raw = pick_first("done_date")
                if done_date_raw:
                    done_date = extract_date_from_text(done_date_raw, ref_today)
                    if done_date or classify_status(done_date_raw) == "done":
                        status_cat = "done"
                        status = f"{done_date_raw}自测完成" if done_date else done_date_raw
                    else:
                        status_cat = classify_status(done_date_raw)
                        status = done_date_raw
                else:
                    status_cat = "todo"
                    status = "待完成"

            explicit_status = pick_first("status")
            if explicit_status:
                status = explicit_status
                status_cat = classify_status(explicit_status)
            elif not has_done_date_col:
                for cell in row:
                    if classify_status(cell) != "unknown" and len(cell) <= 16:
                        status = cell.strip()
                        status_cat = classify_status(status)
                        break

            row_iter = pick_first("iteration")
            iter_date = extract_date_from_text(row_iter, ref_today) or section_date
            final_iter_label = row_iter or iter_label
            note = pick_first("note")
            effort_days = pick_first("effort")
            branch = pick_first("branch")
            # 有父级需求 Banner 时，主标题取正式需求名，具体条目放到 subtask_title
            final_title = current_banner_title or clean_subtask
            tid = make_task_id(page_id or page_title, raw_subtask, seen_task_ids)

            # 汇总任务关联链接：子任务行超链接 -> Banner 分组行超链接 -> 页面顶部承接清单关联链接 -> 工单 Jira 直达
            combined_raw_links: List[Tuple[str, str]] = []
            combined_raw_links.extend(flat_row_links)
            combined_raw_links.extend(current_banner_links)
            if ticket_id and ticket_id in doc_links_by_ticket:
                combined_raw_links.extend(doc_links_by_ticket[ticket_id])
            norm_grp = normalize_detail_key(current_banner_title or final_title)
            if norm_grp and norm_grp in doc_links_by_title:
                combined_raw_links.extend(doc_links_by_title[norm_grp])

            related_links: List[Dict[str, object]] = []
            seen_link_urls: set[str] = set()
            for anchor_txt, raw_href in combined_raw_links:
                norm_url = _normalize_wiki_link_url(raw_href, wiki_base_url)
                if not norm_url or norm_url in seen_link_urls:
                    continue
                seen_link_urls.add(norm_url)
                related_links.append(_classify_related_link(norm_url, anchor_txt, from_wiki=True))

            if ticket_id and jira_base:
                auto_jira_url = f"{jira_base}/browse/{ticket_id}"
                if not any(ticket_id.lower() in str(x.get("url", "")).lower() for x in related_links):
                    related_links.append(
                        {
                            "label": "Jira 需求单",
                            "title": f"{ticket_id}（查看 PRD / 需求详情）",
                            "url": auto_jira_url,
                            "kind": "jira",
                            "from_wiki": False,
                        }
                    )

            matched_in_table += 1
            tasks.append(
                WikiTask(
                    title=final_title,
                    task_id=tid,
                    page_id=page_id,
                    page_url=page_url,
                    ticket_id=ticket_id,
                    group_title=current_banner_title,
                    subtask_title=clean_subtask,
                    raw_subtask=raw_subtask,
                    effort_days=effort_days,
                    branch=branch,
                    status=status,
                    status_category=status_cat,
                    done_date=done_date,
                    done_date_raw=done_date_raw,
                    iteration_label=final_iter_label,
                    iteration_date=iter_date,
                    qa_date=page_qa_date,
                    qa_estimated=page_qa_estimated,
                    owner_matched=owner_hit,
                    platform_hint="、".join(platform_hints),
                    note=note,
                    banner_raw=current_banner_raw,
                    related_links=related_links,
                    source_page=page_title,
                    raw_row=" | ".join(row),
                )
            )

        debug_tables.append(
            {
                "page": page_title,
                "section": section_heading,
                "table_index": tbl_idx,
                "headers": headers,
                "row_count": len(rows) - header_idx - 1,
                "matched_rows": matched_in_table,
            }
        )

    # 解析页面独立任务列表（带勾选框或明确提及姓名）
    for heading, text, checked in parser.list_items:
        t_low = text.lower()
        owner_hit = any(kw in t_low for kw in owner_lowers)
        tm = TICKET_RE.search(text)
        ticket_id = tm.group(1).upper() if tm else ""
        if not owner_hit and not (ticket_id and ticket_id in known_tickets):
            continue
        if checked is True:
            st, st_cat = "已完成", "done"
        elif checked is False:
            st, st_cat = "未完成", "todo"
        else:
            st_cat = classify_status(text)
            st = ""
        sec_date = extract_date_from_text(heading, ref_today) or page_date
        tasks.append(
            WikiTask(
                title=text,
                ticket_id=ticket_id,
                status=st,
                status_category=st_cat,
                iteration_label=heading or page_title,
                iteration_date=sec_date,
                owner_matched=owner_hit,
                source_page=page_title,
                raw_row=text,
            )
        )

    return tasks, debug_tables


def select_recent_pages(
    root_page: Dict[str, object],
    child_pages: List[Dict[str, object]],
    recent_count: int,
    ref_today: dt.date,
) -> List[Dict[str, object]]:
    selected = [root_page]
    if not child_pages:
        return selected

    scored: List[Tuple[int, dt.date, Dict[str, object]]] = []
    for p in child_pages:
        title = str(p.get("title", ""))
        ver = p.get("version") or {}
        when_str = str(ver.get("when", ""))[:10] if isinstance(ver, dict) else ""
        d = extract_date_from_text(title, ref_today) or extract_date_from_text(when_str, ref_today)
        if d is None:
            d = dt.date(1970, 1, 1)
        # 优先保留“当前/最近 21 天内”与“未来 35 天内”的迭代子页面
        delta = (d - ref_today).days
        in_window = 1 if -21 <= delta <= 35 else 0
        scored.append((in_window, d, p))

    # 窗口内页面优先，按日期倒序选取最近若干迭代（至少多保留 1 个以覆盖当前迭代+下一迭代）
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    limit = max(recent_count + 1, 3)
    for _, _, p in scored[:limit]:
        selected.append(p)
    return selected


def filter_recent_iteration_tasks(
    tasks: List[WikiTask],
    recent_count: int,
    ref_today: dt.date,
    known_tickets: set[str],
) -> Tuple[List[WikiTask], List[str]]:
    if not tasks:
        return [], []

    # 收集每个迭代标签的代表日期
    iter_dates: Dict[str, Optional[dt.date]] = {}
    for t in tasks:
        label = t.iteration_label or t.source_page or "默认"
        if label not in iter_dates or (t.iteration_date and not iter_dates[label]):
            iter_dates[label] = t.iteration_date

    dated_labels = [(d, lbl) for lbl, d in iter_dates.items() if d is not None]
    if len(dated_labels) <= recent_count:
        labels = list(iter_dates.keys())
        return tasks, labels

    # 选出最近且临近今天的迭代（覆盖当前迭代 + 下一迭代，自动剔除过老历史迭代）
    past_or_now = sorted([(d, lbl) for d, lbl in dated_labels if d <= ref_today], reverse=True)
    future = sorted([(d, lbl) for d, lbl in dated_labels if d > ref_today])

    recent_past = [(d, lbl) for d, lbl in past_or_now if (ref_today - d).days <= 35]
    if not recent_past and past_or_now:
        recent_past = past_or_now[:1]
    near_future = [(d, lbl) for d, lbl in future if (d - ref_today).days <= 45]
    if not near_future and future:
        near_future = future[:1]

    picked_labels: List[str] = []
    # 先各取最近 1 个未来迭代与最近 1 个当前/刚结束迭代，再按 recent_count 补齐
    for _, lbl in near_future[:1]:
        if lbl not in picked_labels and len(picked_labels) < recent_count:
            picked_labels.append(lbl)
    for _, lbl in recent_past[:1]:
        if lbl not in picked_labels and len(picked_labels) < recent_count:
            picked_labels.append(lbl)
    for _, lbl in recent_past[1:] + near_future[1:]:
        if lbl not in picked_labels and len(picked_labels) < recent_count:
            picked_labels.append(lbl)

    picked_set = set(picked_labels)
    filtered = [
        t
        for t in tasks
        if (t.iteration_label or t.source_page or "默认") in picked_set
        or (t.ticket_id and t.ticket_id in known_tickets)
    ]
    return filtered, picked_labels


def discover_recent_iteration_pages(
    client: ConfluenceClient,
    cfg: Config,
    ref_today: dt.date,
) -> Tuple[str, List[Dict[str, object]]]:
    """
    自动定位当前及最近迭代页面：
    - 若配置页面本身包含子页面（汇总页模式），从中选取最近迭代子页；
    - 若配置页面是具体单次迭代页（如 20261208迭代），自动向上回溯所属年份目录及最新年份目录
      （支持跨迭代、跨年自动追踪，无需每次发版后手动修改 pageId）。
    """
    root_meta = client.fetch_page(cfg.wiki_page_id, with_body=False)
    root_title = str(root_meta.get("title", "")).strip()
    child_metas = client.fetch_child_pages(cfg.wiki_page_id, with_body=False)

    candidate_metas: List[Dict[str, object]] = []
    if child_metas:
        candidate_metas = [root_meta] + child_metas
    else:
        ancestors = root_meta.get("ancestors", [])
        parent_id = ""
        grandparent_id = ""
        if isinstance(ancestors, list) and ancestors:
            parent_id = str(ancestors[-1].get("id", ""))
            if len(ancestors) >= 2:
                grandparent_id = str(ancestors[-2].get("id", ""))

        year_dir_ids: List[str] = []
        if grandparent_id:
            # 顺藤摸瓜检查同级年份目录（如 2026年迭代 -> 2027年迭代），支持自动跨年
            gp_children = client.fetch_child_pages(grandparent_id, with_body=False)
            year_dirs: List[Tuple[int, str]] = []
            for item in gp_children:
                m = re.search(r"(20\d{2})\s*年", str(item.get("title", "")))
                if m:
                    year_dirs.append((int(m.group(1)), str(item.get("id", ""))))
            if year_dirs:
                year_dirs.sort(key=lambda x: x[0], reverse=True)
                for y, yid in year_dirs:
                    if y >= ref_today.year - 1 and len(year_dir_ids) < 2:
                        year_dir_ids.append(yid)
        if parent_id and parent_id not in year_dir_ids:
            year_dir_ids.insert(0, parent_id)

        seen_ids = set()
        for dir_id in year_dir_ids:
            for sib in client.fetch_child_pages(dir_id, with_body=False):
                sid = str(sib.get("id", ""))
                if sid and sid not in seen_ids:
                    seen_ids.add(sid)
                    candidate_metas.append(sib)
        if str(root_meta.get("id", "")) not in seen_ids:
            candidate_metas.append(root_meta)

    # 按迭代日期筛选：保留未来/当前活跃迭代（最多 2 个）+ 刚结束的最近 1 个迭代（21 天内）
    dated_pages: List[Tuple[dt.date, Dict[str, object]]] = []
    undated_pages: List[Dict[str, object]] = []
    for meta in candidate_metas:
        title = str(meta.get("title", ""))
        d = extract_date_from_text(title, ref_today)
        if d is not None:
            dated_pages.append((d, meta))
        else:
            undated_pages.append(meta)

    selected_ids: List[str] = []
    if dated_pages:
        active_or_future = sorted([(d, m) for d, m in dated_pages if d >= ref_today], key=lambda x: x[0])
        recent_past = sorted(
            [(d, m) for d, m in dated_pages if 0 < (ref_today - d).days <= 21],
            key=lambda x: x[0],
            reverse=True,
        )
        # 若所有迭代都在今天之前，至少取最新 2 个
        if not active_or_future:
            latest_past = sorted(dated_pages, key=lambda x: x[0], reverse=True)
            for _, m in latest_past[: max(2, cfg.wiki_recent_iterations)]:
                selected_ids.append(str(m["id"]))
        else:
            for _, m in active_or_future[: max(2, cfg.wiki_recent_iterations)]:
                selected_ids.append(str(m["id"]))
            for _, m in recent_past[:1]:
                mid = str(m["id"])
                if mid not in selected_ids:
                    selected_ids.append(mid)
    else:
        for m in undated_pages[: max(2, cfg.wiki_recent_iterations)]:
            selected_ids.append(str(m["id"]))

    # 仅拉取选中迭代页面的完整正文，减少网络耗时
    full_pages = [client.fetch_page(pid, with_body=True) for pid in selected_ids]
    display_title = (
        f"{ancestors[-1]['title']} / {'、'.join(str(p.get('title', '')) for p in full_pages)}"
        if (not child_metas and isinstance(root_meta.get("ancestors"), list) and root_meta["ancestors"])
        else root_title
    )
    return display_title, full_pages


def fetch_wiki_tasks(cfg: Config, known_tickets: set[str], ref_today: dt.date) -> WikiFetchResult:
    client = ConfluenceClient(cfg)
    if not client.has_credentials():
        return WikiFetchResult(
            ok=False,
            error="尚未配置百联 Wiki PAT，已仅根据本周 Git 提交生成草稿。运行 `weekly-report --init` 配置 PAT 后即可自动对照 Wiki 任务清单。",
        )

    try:
        display_title, target_pages = discover_recent_iteration_pages(client, cfg, ref_today)
    except Exception as exc:
        return WikiFetchResult(ok=False, error=str(exc))

    all_tasks: List[WikiTask] = []
    all_debug_tables: List[Dict[str, object]] = []
    scanned_titles: List[str] = []

    for page in target_pages:
        title = str(page.get("title", "")).strip()
        if title:
            scanned_titles.append(title)
        p_tasks, p_debug = parse_tasks_from_page(
            page,
            cfg.wiki_owner_keywords,
            known_tickets,
            ref_today,
            wiki_base_url=cfg.wiki_base_url,
        )
        all_tasks.extend(p_tasks)
        all_debug_tables.extend(p_debug)

    recent_tasks, picked_iters = filter_recent_iteration_tasks(
        all_tasks, max(cfg.wiki_recent_iterations, len(scanned_titles)), ref_today, known_tickets
    )
    return WikiFetchResult(
        ok=True,
        page_title=display_title,
        tasks=recent_tasks,
        selected_iterations=picked_iters,
        pages_scanned=scanned_titles,
        debug_tables=all_debug_tables,
    )


# -------------------- Git 与 Wiki 交叉对照及周报生成 --------------------


def text_tokens(text: str) -> set[str]:
    clean = re.sub(r"[^\u4e00-\u9fa5a-zA-Z0-9]+", " ", text).lower()
    tokens: set[str] = set()
    for part in clean.split():
        if re.match(r"^[a-z0-9]+$", part):
            if len(part) >= 2:
                tokens.add(part)
        else:
            # 中文按 2-gram 切分，免去外部中文分词依赖
            if len(part) <= 2:
                tokens.add(part)
            else:
                for i in range(len(part) - 1):
                    tokens.add(part[i : i + 2])
    return tokens


def match_wiki_task_to_group(task: WikiTask, groups: Sequence[WorkGroup]) -> Optional[WorkGroup]:
    if task.ticket_id:
        for g in groups:
            if g.ticket_id and g.ticket_id == task.ticket_id:
                return g
    t_tokens = text_tokens(task.title)
    if not t_tokens:
        return None
    best_group = None
    best_score = 0.0
    for g in groups:
        g_tokens = text_tokens(g.title)
        if not g_tokens:
            continue
        inter = len(t_tokens & g_tokens)
        score = inter / max(1, min(len(t_tokens), len(g_tokens)))
        if score >= 0.55 and score > best_score:
            best_score = score
            best_group = g
    return best_group


def summarize_details(details: Sequence[str], max_items: int = 4) -> str:
    if not details:
        return ""
    if len(details) <= max_items:
        return "；".join(details)
    head = "；".join(details[:max_items])
    return f"{head} 等共 {len(details)} 项改造/提交"


def format_prefix(ticket_id: str, title: str, platforms: Sequence[str]) -> str:
    clean_title = title.strip()
    if ticket_id and ticket_id.lower() in clean_title.lower():
        base = clean_title
    elif ticket_id:
        base = f"[{ticket_id}] {clean_title}"
    else:
        base = clean_title
    if platforms:
        return f"{base}（{'/'.join(platforms)}）"
    return base


def is_active_iteration(task: WikiTask, ref_today: dt.date) -> bool:
    # 仅当前/未来迭代（发版日 >= 今天）中的未完成任务才自动计入下周计划，避免已发版旧迭代漏填日期干扰
    if task.iteration_date is None:
        return True
    return task.iteration_date >= ref_today


def build_report_sections(
    groups: Sequence[WorkGroup],
    wiki_result: WikiFetchResult,
    ref_today: dt.date,
    since_date: Optional[dt.date] = None,
) -> Tuple[List[str], List[str]]:
    if since_date is None:
        since_date = ref_today - dt.timedelta(days=6)

    completed_items: List[str] = []
    next_week_items: List[str] = []

    matched_wiki_indices = set()

    # 1. 先按 Git 工作组对照 Wiki 任务（同一工单多端/多子任务全部归并到该工作组）
    group_to_wikis: Dict[str, List[WikiTask]] = {}
    for idx, task in enumerate(wiki_result.tasks):
        grp = match_wiki_task_to_group(task, groups)
        if grp:
            group_to_wikis.setdefault(grp.key, []).append(task)
            matched_wiki_indices.add(idx)

    for grp in groups:
        wtasks = group_to_wikis.get(grp.key, [])
        # 优先采用来自活跃迭代或最完整的 Wiki 正式需求名
        active_wtasks = [wt for wt in wtasks if is_active_iteration(wt, ref_today)]
        primary_wtask = (active_wtasks[0] if active_wtasks else wtasks[0]) if wtasks else None
        title = (
            primary_wtask.title
            if (primary_wtask and len(primary_wtask.title) >= max(4, len(grp.title) // 2))
            else grp.title
        )
        platforms = list(grp.platforms)
        # 仅合并本周已完成的 Wiki 项端别，避免把下周未开工的 H5 端混进本周已完成端别
        done_this_week_subs: List[str] = []
        done_dates: List[dt.date] = []
        explicit_statuses: List[str] = []

        for wt in wtasks:
            is_done_this_week = wt.status_category == "done" and (
                wt.done_date is None or wt.done_date >= since_date
            )
            if is_done_this_week:
                if wt.platform_hint:
                    for p in parse_csv(wt.platform_hint):
                        if p not in platforms:
                            platforms.append(p)
                if wt.subtask_title and wt.subtask_title != wt.title and wt.subtask_title not in done_this_week_subs:
                    done_this_week_subs.append(wt.subtask_title)
                if wt.done_date:
                    done_dates.append(wt.done_date)
            if wt.status and wt.done_date is None and wt.status not in ("待完成",) and wt.status not in explicit_statuses:
                explicit_statuses.append(wt.status)

        prefix = format_prefix(grp.ticket_id or (primary_wtask.ticket_id if primary_wtask else ""), title, platforms)
        detail_summary = summarize_details(grp.details)

        status_suffix = ""
        if done_dates and not any(wt.status_category != "done" for wt in active_wtasks):
            latest_done = max(done_dates)
            status_suffix = f"（{latest_done.month}.{latest_done.day} 已自测完成）"
        elif done_this_week_subs:
            status_suffix = f"（已完成Wiki子项：{len(done_this_week_subs)} 项自测通过）"
        elif explicit_statuses:
            status_suffix = f"（Wiki状态：{'/'.join(explicit_statuses)}）"

        if detail_summary:
            verb = (
                ""
                if detail_summary.startswith(("完成", "已完成", "修复", "新增", "补齐", "优化", "支持", "集成", "调整", "实现"))
                else "完成"
            )
            completed_items.append(f"{prefix}：{verb}{detail_summary}{status_suffix}")
        else:
            completed_items.append(f"{prefix}：完成代码开发与提交{status_suffix}")

        # 对照当前/未来活跃迭代，检查该工单是否还有未完成（未填完成日期）的本人子任务
        pending_active = [
            wt
            for wt in active_wtasks
            if wt.owner_matched and wt.status_category in ("todo", "in_progress")
        ]
        if pending_active:
            pend_platforms: List[str] = []
            pend_subs: List[str] = []
            iter_tag = pending_active[0].iteration_label
            for wt in pending_active:
                for p in parse_csv(wt.platform_hint):
                    if p not in pend_platforms:
                        pend_platforms.append(p)
                sub = wt.subtask_title or wt.title
                if sub and sub not in pend_subs:
                    pend_subs.append(sub)
            pend_prefix = format_prefix(
                grp.ticket_id or pending_active[0].ticket_id,
                title,
                pend_platforms or grp.platforms,
            )
            iter_suffix = f"（{iter_tag}）" if iter_tag else ""
            if pend_subs and not (len(pend_subs) == 1 and pend_subs[0] == title):
                next_week_items.append(f"{pend_prefix}：推进并完成「{'；'.join(pend_subs)}」自测与联调{iter_suffix}")
            else:
                next_week_items.append(f"继续推进 {pend_prefix} 的开发联调、提测及问题修复{iter_suffix}")
        elif not wtasks:
            # 无 Wiki 对照时，如果提交在未来发版日期分支（如 dev_20261208），智能推导下周跟进项
            future_branch_dates = [
                d
                for br in grp.branches
                for d in [extract_date_from_text(br, ref_today)]
                if d and d > ref_today + dt.timedelta(days=3)
            ]
            if future_branch_dates:
                target_d = min(future_branch_dates)
                next_week_items.append(f"跟进 {prefix}（{target_d.isoformat()} 迭代）的测试验收与问题修复")

    # 2. 处理 Wiki 上本周无 Git 提交、但属于“王青霞”的任务（不同端分开列项，不强行合并多端）
    unmatched_done: OrderedDict[str, List[WikiTask]] = OrderedDict()
    unmatched_plan: OrderedDict[str, List[WikiTask]] = OrderedDict()

    for idx, task in enumerate(wiki_result.tasks):
        if idx in matched_wiki_indices or not task.owner_matched:
            continue
        plat_key = normalize_detail_key(task.platform_hint) or "default"
        group_key = f"{task.iteration_label}::{task.ticket_id or normalize_detail_key(task.title)}::{plat_key}"
        if task.status_category == "done":
            # 仅纳入完成日期在本周内（或无具体完成日期但属于活跃迭代）的任务，跳过几周前已完成的老任务
            if task.done_date is not None:
                if since_date <= task.done_date <= ref_today:
                    unmatched_done.setdefault(group_key, []).append(task)
            elif is_active_iteration(task, ref_today) or (
                task.iteration_date and (ref_today - task.iteration_date).days <= 7
            ):
                unmatched_done.setdefault(group_key, []).append(task)
        else:
            # 下周计划仅从当前/未来活跃迭代提取，不把已过发版日的历史迭代空日期行混入
            if is_active_iteration(task, ref_today):
                unmatched_plan.setdefault(group_key, []).append(task)

    for task_list in unmatched_done.values():
        first = task_list[0]
        platforms: List[str] = []
        subs: List[str] = []
        for t in task_list:
            for p in parse_csv(t.platform_hint):
                if p not in platforms:
                    platforms.append(p)
            sub = t.subtask_title or t.title
            if sub and sub != first.title and sub not in subs:
                subs.append(sub)
        prefix = format_prefix(first.ticket_id, first.title, platforms)
        iter_tag = f"（{first.iteration_label}）" if first.iteration_label and first.iteration_label != first.source_page else ""
        if subs:
            completed_items.append(f"{prefix}：完成{'；'.join(subs)}（{first.status or '已完成'}）{iter_tag}")
        else:
            completed_items.append(f"{prefix}：{first.status or '已完成'}{iter_tag}")

    for task_list in unmatched_plan.values():
        first = task_list[0]
        platforms = []
        subs = []
        for t in task_list:
            for p in parse_csv(t.platform_hint):
                if p not in platforms:
                    platforms.append(p)
            sub = t.subtask_title or t.title
            if sub and sub != first.title and sub not in subs:
                subs.append(sub)
        prefix = format_prefix(first.ticket_id, first.title, platforms)
        iter_tag = f"（{first.iteration_label}）" if first.iteration_label else ""
        if subs:
            next_week_items.append(f"{prefix}：开发并完成{'；'.join(subs)}{iter_tag}")
        else:
            st_desc = f"（当前状态：{first.status}）" if first.status and first.status != "待完成" else ""
            next_week_items.append(f"开发/推进 {prefix}{st_desc}{iter_tag}")

    # 3. 兜底去重，保证条目整洁
    def dedup(items: List[str]) -> List[str]:
        seen = set()
        out: List[str] = []
        for it in items:
            norm = normalize_detail_key(it)
            if norm not in seen:
                seen.add(norm)
                out.append(it)
        return out

    completed_items = dedup(completed_items)
    next_week_items = dedup(next_week_items)

    if not completed_items:
        completed_items.append("本周未检测到符合条件的 Git 提交或 Wiki 已完成任务（可调整 --days 或检查仓库分支）。")
    if not next_week_items:
        if not wiki_result.ok:
            next_week_items.append("跟进本周已开发需求的测试回归与线上验证（配置 Wiki PAT 后将自动同步下迭代任务清单）。")
        else:
            next_week_items.append("跟进本周已提测需求的测试回归、问题修复及下一迭代需求评审排期。")

    return completed_items, next_week_items


def render_markdown(
    start_date: dt.date,
    end_date: dt.date,
    completed_items: Sequence[str],
    next_week_items: Sequence[str],
) -> str:
    lines = [
        f"# 工作周报（{start_date.isoformat()} ~ {end_date.isoformat()}）",
        "",
        "## 一、本周已完成工作内容",
    ]
    for i, item in enumerate(completed_items, start=1):
        lines.append(f"{i}. {item}")

    lines.extend(
        [
            "",
            "## 二、下周计划工作内容",
        ]
    )
    for i, item in enumerate(next_week_items, start=1):
        lines.append(f"{i}. {item}")

    return "\n".join(lines) + "\n"


def send_macos_notification(title: str, subtitle: str, message: str) -> None:
    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace('"', '\\"')

    script = f'display notification "{esc(message)}" with title "{esc(title)}" subtitle "{esc(subtitle)}"'
    subprocess.run(["osascript", "-e", script], capture_output=True, text=True, check=False)


def copy_to_clipboard(text: str) -> bool:
    proc = subprocess.run(["pbcopy"], input=text, text=True, check=False)
    return proc.returncode == 0


# -------------------- 交互配置与诊断命令 --------------------


def run_init_wizard(config_path: Path) -> int:
    cfg = load_config(config_path)
    print("=== 周报助手配置向导 ===")
    print(f"配置文件路径：{config_path}")
    print("\n百联 Wiki 个人访问令牌（PAT）获取方式：")
    print(f"  1. 浏览器登录 {cfg.wiki_base_url}")
    print("  2. 点击右上角个人头像 -> 个人资料 / 设置 -> 个人访问令牌（Personal Access Tokens）")
    print("  3. 点击「创建令牌」，名称填 weekly-report，复制生成的令牌粘贴到下方\n")

    pat = sanitize_secret(getpass.getpass("请输入百联 Wiki PAT（直接回车保留当前配置）："))
    updates: Dict[str, str] = {}
    if pat:
        updates["WIKI_PAT"] = pat

    owner_input = input(
        f"Wiki 姓名匹配关键字（当前: {','.join(cfg.wiki_owner_keywords)}，回车保持不变）："
    ).strip()
    if owner_input:
        updates["WIKI_OWNER_KEYWORDS"] = owner_input

    if updates:
        save_config_kv(config_path, updates)
        print("已保存配置（文件权限已设为 600）。")
    else:
        print("未修改配置。")

    cfg = load_config(config_path)
    print("\n正在验证百联 Wiki 连接与页面解析...")
    res = fetch_wiki_tasks(cfg, set(), dt.date.today())
    if not res.ok:
        print(f"连接失败：{res.error}", file=sys.stderr)
        return 1

    print(f"连接成功！页面标题：{res.page_title}")
    print(f"扫描页面数：{len(res.pages_scanned)}（{', '.join(res.pages_scanned[:5])}）")
    print(f"命中最近迭代任务数：{len(res.tasks)}")
    for idx, t in enumerate(res.tasks[:8], start=1):
        print(f"  {idx}. [{t.status or '未标状态'}] {t.ticket_id} {t.title} ({t.iteration_label})")
    if not res.tasks:
        print("提示：连接成功但暂未命中任务，可运行 `weekly-report --inspect-wiki` 查看表头结构以便微调。")
    return 0


def run_inspect_wiki(cfg: Config) -> int:
    res = fetch_wiki_tasks(cfg, set(), dt.date.today())
    if not res.ok:
        print(f"读取失败：{res.error}", file=sys.stderr)
        return 1

    print(f"主页面：{res.page_title}")
    print(f"已扫描页面（{len(res.pages_scanned)}）：{', '.join(res.pages_scanned)}")
    print(f"选中的最近迭代：{', '.join(res.selected_iterations) or '无'}")
    print("\n--- 检测到的表格结构 ---")
    for tbl in res.debug_tables:
        print(
            f"- 页面《{tbl['page']}》 区块「{tbl['section'] or '主正文'}」 表#{tbl['table_index']}: "
            f"共 {tbl['row_count']} 行，命中 {tbl['matched_rows']} 行 | 表头: {tbl['headers']}"
        )
    print(f"\n--- 命中的本人任务（共 {len(res.tasks)} 条） ---")
    for i, t in enumerate(res.tasks, start=1):
        sub = f" -> {t.subtask_title}" if t.subtask_title and t.subtask_title != t.title else ""
        print(
            f"{i}. [{t.status_category}:{t.status or '-'}] "
            f"工单={t.ticket_id or '-'} | 端={t.platform_hint or '-'} | 迭代={t.iteration_label} | {t.title}{sub}"
        )
    return 0


# -------------------- 本地进度管理、安全同步 Wiki 与菜单栏 JSON 接口 --------------------


def _read_json_file(path: Path) -> Dict[str, object]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json_file(path: Path, data: Dict[str, object], mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.chmod(path, mode)


def load_local_progress() -> Dict[str, Dict[str, object]]:
    raw = _read_json_file(LOCAL_PROGRESS_PATH)
    overrides = raw.get("overrides", {})
    return overrides if isinstance(overrides, dict) else {}


def save_local_progress(overrides: Dict[str, Dict[str, object]]) -> None:
    _write_json_file(LOCAL_PROGRESS_PATH, {"overrides": overrides, "updated_at": dt.datetime.now().isoformat(timespec="seconds")})


def apply_local_overrides_to_tasks(tasks: Sequence[WikiTask], ref_today: dt.date) -> List[WikiTask]:
    overrides = load_local_progress()
    expanded: List[WikiTask] = []
    for t in tasks:
        platforms = parse_csv(t.platform_hint)
        ov = overrides.get(t.task_id) if overrides else None
        sub_done_map = ov.get("sub_done") if isinstance(ov, dict) and isinstance(ov.get("sub_done"), dict) else None

        # 多端同行任务拆分成按端独立的条目，保证周报中不同端互不合并且准确反映每个端的勾选进度
        if len(platforms) >= 2:
            for plat in platforms:
                sub_t = WikiTask(**t.__dict__)
                sub_t.platform_hint = plat
                if sub_done_map and isinstance(sub_done_map.get(plat), dict):
                    sd = sub_done_map[plat]
                    is_done = bool(sd.get("done"))
                    ov_date_raw = str(sd.get("done_date", "")).strip()
                    if is_done:
                        sub_t.status_category = "done"
                        sub_t.done_date_raw = ov_date_raw or f"{ref_today.month}.{ref_today.day}"
                        sub_t.done_date = extract_date_from_text(sub_t.done_date_raw, ref_today) or ref_today
                        sub_t.status = f"{sub_t.done_date_raw}本地勾选"
                    else:
                        sub_t.status_category = "todo"
                        sub_t.done_date_raw = ""
                        sub_t.done_date = None
                        sub_t.status = "待完成"
                elif isinstance(ov, dict):
                    is_done = bool(ov.get("done"))
                    ov_date_raw = str(ov.get("done_date", "")).strip()
                    if is_done:
                        sub_t.status_category = "done"
                        sub_t.done_date_raw = ov_date_raw or f"{ref_today.month}.{ref_today.day}"
                        sub_t.done_date = extract_date_from_text(sub_t.done_date_raw, ref_today) or ref_today
                        sub_t.status = f"{sub_t.done_date_raw}本地勾选"
                    else:
                        sub_t.status_category = "todo"
                        sub_t.done_date_raw = ""
                        sub_t.done_date = None
                        sub_t.status = "待完成"
                expanded.append(sub_t)
            continue

        if isinstance(ov, dict):
            is_done = bool(ov.get("done"))
            ov_date_raw = str(ov.get("done_date", "")).strip()
            if is_done:
                t.status_category = "done"
                t.done_date_raw = ov_date_raw or f"{ref_today.month}.{ref_today.day}"
                t.done_date = extract_date_from_text(t.done_date_raw, ref_today) or ref_today
                t.status = f"{t.done_date_raw}本地勾选"
            else:
                t.status_category = "todo"
                t.done_date_raw = ""
                t.done_date = None
                t.status = "待完成"
        expanded.append(t)
    return expanded


def _parse_effort_float(raw: str) -> float:
    m = re.search(r"\d+(?:\.\d+)?", raw or "")
    if not m:
        return 0.0
    try:
        return float(m.group(0))
    except ValueError:
        return 0.0


def _build_sub_items_for_task(
    tid: str,
    platforms: Sequence[str],
    wiki_done: bool,
    wiki_done_date: str,
    ov: Optional[Dict[str, object]],
) -> Tuple[List[Dict[str, object]], bool, str, bool, bool]:
    """
    为多端同行任务构建可逐个勾选的子条目列表。
    返回：(sub_items, effective_done, effective_done_date, wiki_dirty, has_local_sub_change)
    """
    if len(platforms) < 2:
        if isinstance(ov, dict):
            ov_done = bool(ov.get("done", False))
            ov_date = str(ov.get("done_date", ""))
            if ov_done == wiki_done:
                return [], wiki_done, wiki_done_date, False, False
            return [], ov_done, (ov_date if ov_done else ""), True, False
        return [], wiki_done, wiki_done_date, False, False

    sub_map = ov.get("sub_done") if isinstance(ov, dict) and isinstance(ov.get("sub_done"), dict) else {}
    has_parent_ov = isinstance(ov, dict) and "done" in ov and not sub_map

    sub_items: List[Dict[str, object]] = []
    any_diff_from_wiki = False
    for plat in platforms:
        sub_id = f"{tid}::plat::{plat}"
        if isinstance(sub_map.get(plat), dict):
            sd = sub_map[plat]
            s_done = bool(sd.get("done", False))
            s_date = str(sd.get("done_date", "")) if s_done else ""
        elif has_parent_ov:
            s_done = bool(ov.get("done", False))
            s_date = str(ov.get("done_date", "")) if s_done else ""
        else:
            s_done = wiki_done
            s_date = wiki_done_date if wiki_done else ""
        s_dirty = s_done != wiki_done
        if s_dirty:
            any_diff_from_wiki = True
        sub_items.append(
            {
                "sub_id": sub_id,
                "platform": plat,
                "done": s_done,
                "done_date": s_date,
                "dirty": s_dirty,
            }
        )

    all_done = all(bool(s["done"]) for s in sub_items)
    # 只有当所有端子条目全部完成（或从已完成改为非全完成）时，整行状态才与 Wiki 不同、才允许同步写回 Wiki
    wiki_dirty = all_done != wiki_done
    if all_done:
        dates = [str(s["done_date"]) for s in sub_items if s.get("done_date")]
        eff_date = dates[-1] if dates else wiki_done_date
    else:
        eff_date = ""
    return sub_items, all_done, eff_date, wiki_dirty, any_diff_from_wiki


def _merge_overrides_into_state(raw_state: Dict[str, object]) -> Dict[str, object]:
    overrides = load_local_progress()
    state = json.loads(json.dumps(raw_state, ensure_ascii=False))
    iterations = state.get("iterations", [])
    if not isinstance(iterations, list):
        return state

    stale_ids: List[str] = []
    total_dirty = 0
    today = dt.date.today()
    for it in iterations:
        if not it.get("qa_date") and it.get("iteration_date"):
            rel_d = extract_date_from_text(str(it.get("iteration_date", "")), today)
            if rel_d:
                est_qa = estimate_qa_date(rel_d)
                it["qa_date"] = est_qa.isoformat()
                it["qa_estimated"] = True
        if it.get("qa_date"):
            qa_d = extract_date_from_text(str(it.get("qa_date", "")), today)
            if qa_d:
                it["qa_days_remaining"] = (qa_d - today).days
                it["qa_dev_days"] = count_dev_days_until_qa(qa_d, today)
        tasks = it.get("tasks", [])
        if not isinstance(tasks, list):
            continue
        it_dirty = 0
        it_local_changes = 0
        for task in tasks:
            tid = str(task.get("task_id", ""))
            wiki_done = bool(task.get("wiki_done", False))
            wiki_done_date = str(task.get("wiki_done_date", ""))
            platforms = task.get("platforms", [])
            if not isinstance(platforms, list):
                platforms = []
            platforms = merge_uniapp_platforms([str(p) for p in platforms])
            task["platforms"] = platforms
            if not task.get("links") and task.get("ticket_id"):
                tk = str(task.get("ticket_id", "")).strip()
                p_url = str(task.get("page_url", "") or it.get("page_url", ""))
                jb = _infer_jira_base_url(p_url or DEFAULT_WIKI_BASE_URL)
                if tk and jb:
                    task["links"] = [
                        {
                            "label": "Jira 需求单",
                            "title": f"{tk}（查看 PRD / 需求详情）",
                            "url": f"{jb}/browse/{tk}",
                            "kind": "jira",
                            "from_wiki": False,
                        }
                    ]
            ov = overrides.get(tid)

            sub_items, eff_done, eff_date, wiki_dirty, has_local_sub = _build_sub_items_for_task(
                tid, platforms, wiki_done, wiki_done_date, ov if isinstance(ov, dict) else None
            )
            task["sub_items"] = sub_items
            task["done"] = eff_done
            task["done_date"] = eff_date
            task["dirty"] = wiki_dirty
            task["has_local_change"] = wiki_dirty or has_local_sub

            if isinstance(ov, dict) and not wiki_dirty and not has_local_sub:
                stale_ids.append(tid)
            if wiki_dirty:
                it_dirty += 1
                total_dirty += 1
            if wiki_dirty or has_local_sub:
                it_local_changes += 1
        it["dirty_count"] = it_dirty
        it["local_change_count"] = it_local_changes

    if stale_ids:
        for sid in stale_ids:
            overrides.pop(sid, None)
        save_local_progress(overrides)

    state["dirty_count"] = total_dirty
    return state


def build_app_state(cfg: Config, ref_today: dt.date, use_cache_only: bool = False) -> Dict[str, object]:
    cached = _read_json_file(STATE_CACHE_PATH)
    if use_cache_only and cached.get("iterations"):
        merged = _merge_overrides_into_state(cached)
        merged["offline_cache"] = False
        return merged

    wiki_res = fetch_wiki_tasks(cfg, set(), ref_today)
    if not wiki_res.ok:
        if cached.get("iterations"):
            merged = _merge_overrides_into_state(cached)
            merged["ok"] = True
            merged["offline_cache"] = True
            merged["error"] = wiki_res.error
            return merged
        return {
            "ok": False,
            "offline_cache": False,
            "error": wiki_res.error,
            "synced_at": "",
            "active_page_id": cfg.wiki_page_id,
            "dirty_count": 0,
            "iterations": [],
        }

    iter_map: OrderedDict[str, Dict[str, object]] = OrderedDict()
    for t in wiki_res.tasks:
        if not t.owner_matched:
            continue
        pid = t.page_id or t.source_page
        if pid not in iter_map:
            days_rem = (t.iteration_date - ref_today).days if t.iteration_date else None
            qa_d, qa_est = resolve_qa_date(t.iteration_date, t.qa_date, ref_today)
            qa_rem = (qa_d - ref_today).days if qa_d else None
            qa_dev = count_dev_days_until_qa(qa_d, ref_today)
            iter_map[pid] = {
                "page_id": t.page_id,
                "title": t.source_page or t.iteration_label,
                "iteration_date": t.iteration_date.isoformat() if t.iteration_date else "",
                "days_remaining": days_rem,
                "qa_date": qa_d.isoformat() if qa_d else "",
                "qa_days_remaining": qa_rem,
                "qa_dev_days": qa_dev,
                "qa_estimated": qa_est,
                "page_url": t.page_url or f"{cfg.wiki_base_url}/pages/viewpage.action?pageId={t.page_id}",
                "dirty_count": 0,
                "tasks": [],
            }
        wiki_done = t.status_category == "done"
        iter_map[pid]["tasks"].append(
            {
                "task_id": t.task_id,
                "page_id": t.page_id,
                "ticket_id": t.ticket_id,
                "group_title": t.group_title or t.title,
                "subtask_title": t.subtask_title or t.title,
                "raw_subtask": t.raw_subtask or t.subtask_title or t.title,
                "platforms": parse_csv(t.platform_hint),
                "effort_days": _parse_effort_float(t.effort_days),
                "effort_text": t.effort_days,
                "branch": t.branch,
                "note": t.note,
                "banner_raw": t.banner_raw,
                "page_url": t.page_url or f"{cfg.wiki_base_url}/pages/viewpage.action?pageId={t.page_id}",
                "links": t.related_links,
                "wiki_done": wiki_done,
                "wiki_done_date": t.done_date_raw,
                "done": wiki_done,
                "done_date": t.done_date_raw,
                "dirty": False,
            }
        )

    iterations = list(iter_map.values())
    # 默认激活第一个当前/未来活跃迭代（如 20261208迭代），否则取第一个
    active_page_id = ""
    for it in iterations:
        dr = it.get("days_remaining")
        if isinstance(dr, int) and dr >= 0:
            active_page_id = str(it.get("page_id", ""))
            break
    if not active_page_id and iterations:
        active_page_id = str(iterations[0].get("page_id", ""))

    raw_state: Dict[str, object] = {
        "ok": True,
        "offline_cache": False,
        "error": "",
        "synced_at": dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "active_page_id": active_page_id,
        "dirty_count": 0,
        "iterations": iterations,
    }
    _write_json_file(STATE_CACHE_PATH, raw_state)
    return _merge_overrides_into_state(raw_state)


def toggle_local_task(cfg: Config, target_id: str, ref_today: dt.date) -> Dict[str, object]:
    state = build_app_state(cfg, ref_today, use_cache_only=True)
    overrides = load_local_progress()

    # 支持直接传子条目 ID（<task_id>::plat::<platform>）逐端打钩，也支持传父 task_id 一键全选/取消
    sub_platform: Optional[str] = None
    if "::plat::" in target_id:
        task_id, sub_platform = target_id.split("::plat::", 1)
    else:
        task_id = target_id

    found_task: Optional[Dict[str, object]] = None
    for it in state.get("iterations", []):
        for task in it.get("tasks", []):
            if str(task.get("task_id", "")) == task_id:
                found_task = task
                break
        if found_task:
            break

    if found_task is None:
        return {"ok": False, "error": f"未找到任务 {target_id}，请先刷新迭代数据。"}

    wiki_done = bool(found_task.get("wiki_done", False))
    today_label = f"{ref_today.month}.{ref_today.day}"
    sub_items = found_task.get("sub_items", [])
    if not isinstance(sub_items, list):
        sub_items = []

    if sub_items:
        # 多端任务：维护每个端的独立完成状态
        new_sub_map: Dict[str, Dict[str, object]] = {}
        if sub_platform is not None:
            for s in sub_items:
                p = str(s.get("platform", ""))
                cur_done = bool(s.get("done", False))
                cur_date = str(s.get("done_date", ""))
                if p == sub_platform:
                    toggled = not cur_done
                    new_sub_map[p] = {"done": toggled, "done_date": today_label if toggled else ""}
                else:
                    new_sub_map[p] = {"done": cur_done, "done_date": cur_date if cur_done else ""}
        else:
            # 点击多端任务的父圆圈：尚未全勾则一键全勾，已全勾则一键全取消
            target_all = not bool(found_task.get("done", False))
            for s in sub_items:
                p = str(s.get("platform", ""))
                new_sub_map[p] = {"done": target_all, "done_date": today_label if target_all else ""}

        all_done = all(bool(v["done"]) for v in new_sub_map.values())
        any_diff_from_wiki = any(bool(v["done"]) != wiki_done for v in new_sub_map.values())
        if not any_diff_from_wiki:
            overrides.pop(task_id, None)
        else:
            overrides[task_id] = {
                "page_id": str(found_task.get("page_id", "")),
                "raw_subtask": str(found_task.get("raw_subtask", "")),
                "done": all_done,
                "done_date": today_label if all_done else "",
                "sync_ready": all_done != wiki_done,
                "sub_done": new_sub_map,
                "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
            }
    else:
        new_done = not bool(found_task.get("done", False))
        if new_done == wiki_done:
            overrides.pop(task_id, None)
        else:
            overrides[task_id] = {
                "page_id": str(found_task.get("page_id", "")),
                "raw_subtask": str(found_task.get("raw_subtask", "")),
                "done": new_done,
                "done_date": today_label if new_done else "",
                "sync_ready": True,
                "updated_at": dt.datetime.now().isoformat(timespec="seconds"),
            }

    save_local_progress(overrides)
    cached = _read_json_file(STATE_CACHE_PATH)
    return _merge_overrides_into_state(cached)


def discard_local_changes(cfg: Config, ref_today: dt.date, page_id: Optional[str] = None) -> Dict[str, object]:
    overrides = load_local_progress()
    if page_id:
        overrides = {k: v for k, v in overrides.items() if str(v.get("page_id", "")) != page_id}
    else:
        overrides = {}
    save_local_progress(overrides)
    return build_app_state(cfg, ref_today, use_cache_only=True)


def _strip_html_text(fragment: str) -> str:
    # 轻量去标签并解码 &amp; / &nbsp; 等实体，确保与 HTMLParser 解析出的文本完全一致
    text = re.sub(r"<[^>]+>", " ", fragment)
    return clean_text(html.unescape(text))


GREEN_HIGHLIGHT_HEX = "#e3fcef"
GREEN_HIGHLIGHT_CLASS = f"highlight-{GREEN_HIGHLIGHT_HEX}"


def _format_td_open_tag(open_tag: str, mark_green: bool, ensure_right_align: bool = False) -> str:
    """
    无损更新 Confluence storage <td> 开标签的背景高亮属性：
    - mark_green=True：添加 class="highlight-#e3fcef" 与 data-highlight-colour="#e3fcef"
    - mark_green=False：移除绿色高亮 class 与 data-highlight-colour 属性
    """
    tag = open_tag
    if mark_green:
        cls_m = re.search(r'\bclass=(["\'])(.*?)\1', tag, flags=re.IGNORECASE)
        if cls_m:
            quote = cls_m.group(1)
            tokens = [t for t in cls_m.group(2).split() if not t.lower().startswith("highlight-#")]
            tokens.insert(0, GREEN_HIGHLIGHT_CLASS)
            new_cls = f'class={quote}{" ".join(tokens)}{quote}'
            tag = tag[: cls_m.start()] + new_cls + tag[cls_m.end() :]
        else:
            tag = re.sub(r"^<td\b", f'<td class="{GREEN_HIGHLIGHT_CLASS}"', tag, count=1, flags=re.IGNORECASE)

        if re.search(r'\bdata-highlight-colour=(["\']).*?\1', tag, flags=re.IGNORECASE):
            tag = re.sub(
                r'\bdata-highlight-colour=(["\']).*?\1',
                f'data-highlight-colour="{GREEN_HIGHLIGHT_HEX}"',
                tag,
                count=1,
                flags=re.IGNORECASE,
            )
        else:
            tag = re.sub(r"\s*>$", f' data-highlight-colour="{GREEN_HIGHLIGHT_HEX}">', tag, count=1)

        if ensure_right_align and not re.search(r"\bstyle=", tag, flags=re.IGNORECASE):
            tag = re.sub(r"\s*>$", ' style="text-align: right;">', tag, count=1)
    else:
        cls_m = re.search(r'\s*\bclass=(["\'])(.*?)\1', tag, flags=re.IGNORECASE)
        if cls_m:
            quote = cls_m.group(1)
            tokens = [t for t in cls_m.group(2).split() if not t.lower().startswith("highlight-#")]
            if tokens:
                new_cls = f' class={quote}{" ".join(tokens)}{quote}'
                tag = tag[: cls_m.start()] + new_cls + tag[cls_m.end() :]
            else:
                tag = tag[: cls_m.start()] + tag[cls_m.end() :]
        tag = re.sub(r'\s*\bdata-highlight-colour=(["\']).*?\1', "", tag, flags=re.IGNORECASE)
    return tag


def _extract_int_attr(open_tag: str, attr_name: str, default: int = 1) -> int:
    m = re.search(rf'\b{attr_name}=(["\']?)(\d+)\1', open_tag, flags=re.IGNORECASE)
    if m:
        try:
            return max(1, int(m.group(2)))
        except ValueError:
            return default
    return default


def _build_patched_tr(
    tr_str: str,
    td_matches: Sequence[re.Match[str]],
    done_phys_idx: int,
    new_done: bool,
    new_inner: Optional[str],
) -> str:
    """
    构造更新后的整行 <tr>：
    - 将本行所有非跨行共享（rowspan==1 且 colspan==1）的 <td> 同步标绿或去绿
    - 若提供了 new_inner，则同步更新完成日期单元格内容（并在首次填日期时补齐右对齐样式）
    """
    pieces: List[str] = []
    cursor = 0
    for idx, td_m in enumerate(td_matches):
        pieces.append(tr_str[cursor : td_m.start()])
        open_tag, inner_html, close_tag = td_m.group(1), td_m.group(2), td_m.group(3)
        rspan = _extract_int_attr(open_tag, "rowspan", 1)
        cspan = _extract_int_attr(open_tag, "colspan", 1)
        is_done_cell = idx == done_phys_idx
        if rspan == 1 and cspan == 1:
            open_tag = _format_td_open_tag(
                open_tag,
                mark_green=new_done,
                ensure_right_align=(is_done_cell and new_done),
            )
        if is_done_cell and new_inner is not None:
            inner_html = new_inner
        pieces.append(f"{open_tag}{inner_html}{close_tag}")
        cursor = td_m.end()
    pieces.append(tr_str[cursor:])
    return "".join(pieces)


def patch_storage_done_dates(
    storage_html: str,
    owner_keywords: Sequence[str],
    changes: Sequence[Dict[str, object]],
    auto_fix_green: bool = True,
) -> Tuple[str, List[str], List[str], int]:
    """
    安全修改 Confluence storage XHTML 中本人任务行的完成状态：
    - 精确跟踪 rowspan/colspan 计算逻辑列对应的真实 <td> 下标，防止跨行单元格导致列错位
    - 完成时将本人所在行标记为 Confluence 标准绿色（#e3fcef）并填入完成日期；取消时移除绿色并清空日期
    - 自动补齐同页面中本人已填完成日期但漏标绿色的历史行
    - 整页其余所有行、宏与同事内容 100% 字节级保持不变
    """
    owner_lowers = [k.lower() for k in owner_keywords if k.strip()]
    table_iter = list(re.finditer(r"<table\b[^>]*>.*?</table>", storage_html, flags=re.DOTALL | re.IGNORECASE))
    if not table_iter:
        raise RuntimeError("Wiki 页面中未找到任务表格，已中止写入以保护页面。")

    # 汇总页面内所有本人任务行的精确定位信息
    parsed_rows: List[Dict[str, object]] = []
    found_done_header = False

    for tbl_m in table_iter:
        tbl_start = tbl_m.start()
        tbl_str = tbl_m.group(0)
        tr_iter = list(re.finditer(r"<tr\b[^>]*>.*?</tr>", tbl_str, flags=re.DOTALL | re.IGNORECASE))
        if not tr_iter:
            continue

        title_col = 0
        owner_col = 1
        done_col = -1
        header_tr_idx = -1
        for idx, m in enumerate(tr_iter[:5]):
            cells = re.findall(r"<(?:th|td)\b[^>]*>.*?</(?:th|td)>", m.group(0), flags=re.DOTALL | re.IGNORECASE)
            headers = [_strip_html_text(c) for c in cells]
            cmap = map_columns(headers)
            if cmap["done_date"]:
                done_col = cmap["done_date"][0]
                if cmap["title"]:
                    title_col = cmap["title"][0]
                if cmap["owner"]:
                    owner_col = cmap["owner"][0]
                header_tr_idx = idx
                found_done_header = True
                break

        if done_col < 0:
            continue

        active_spans: Dict[int, int] = {}
        for tr_idx, tr_m in enumerate(tr_iter):
            if tr_idx <= header_tr_idx:
                continue
            tr_str = tr_m.group(0)
            td_matches = list(re.finditer(r"(<td\b[^>]*>)(.*?)(</td>)", tr_str, flags=re.DOTALL | re.IGNORECASE))

            # 计算逻辑列 -> 当前行物理 td 索引映射，同时维护跨行 rowspan 占用
            logical_to_phys: Dict[int, int] = {}
            next_spans: Dict[int, int] = {col: rem - 1 for col, rem in active_spans.items() if rem > 1}
            logical_col = 0
            for phys_idx, td_m in enumerate(td_matches):
                while active_spans.get(logical_col, 0) > 0:
                    logical_col += 1
                open_tag = td_m.group(1)
                rspan = _extract_int_attr(open_tag, "rowspan", 1)
                cspan = _extract_int_attr(open_tag, "colspan", 1)
                for c_off in range(cspan):
                    logical_to_phys[logical_col + c_off] = phys_idx
                    if rspan > 1:
                        next_spans[logical_col + c_off] = rspan - 1
                logical_col += cspan
            active_spans = next_spans

            # 跳过整行合并的需求分组 Banner 行
            if len(td_matches) == 1 and _extract_int_attr(td_matches[0].group(1), "colspan", 1) >= 3:
                continue
            if title_col not in logical_to_phys or owner_col not in logical_to_phys or done_col not in logical_to_phys:
                continue

            p_title = logical_to_phys[title_col]
            p_owner = logical_to_phys[owner_col]
            p_done = logical_to_phys[done_col]
            if len({p_title, p_owner, p_done}) < 3:
                continue

            cell_title = _strip_html_text(td_matches[p_title].group(2))
            cell_owner = _strip_html_text(td_matches[p_owner].group(2)).lower()
            cell_done_text = _strip_html_text(td_matches[p_done].group(2))
            if owner_lowers and not any(kw in cell_owner for kw in owner_lowers):
                continue

            parsed_rows.append(
                {
                    "abs_start": tbl_start + tr_m.start(),
                    "abs_end": tbl_start + tr_m.end(),
                    "tr_str": tr_str,
                    "td_matches": td_matches,
                    "done_phys_idx": p_done,
                    "norm_title": normalize_detail_key(cell_title),
                    "done_text": cell_done_text,
                }
            )

    if not found_done_header:
        raise RuntimeError("未在表头中定位到「完成日期（自测过）」列，已中止写入以保护页面。")

    row_edits: Dict[Tuple[int, int], str] = {}
    synced_ids: List[str] = []
    failed_msgs: List[str] = []

    for ch in changes:
        tid = str(ch.get("task_id", ""))
        target_norm = normalize_detail_key(str(ch.get("raw_subtask", "")))
        new_done = bool(ch.get("done", False))
        new_date = str(ch.get("done_date", "")).strip()
        new_inner = html.escape(new_date) if (new_done and new_date) else "<br />"

        hits = [r for r in parsed_rows if r["norm_title"] == target_norm]
        if len(hits) == 1:
            r = hits[0]
            key = (int(r["abs_start"]), int(r["abs_end"]))
            new_tr = _build_patched_tr(
                str(r["tr_str"]),
                r["td_matches"],  # type: ignore[arg-type]
                int(r["done_phys_idx"]),
                new_done=new_done,
                new_inner=new_inner,
            )
            row_edits[key] = new_tr
            synced_ids.append(tid)
        elif len(hits) == 0:
            failed_msgs.append(f"未在 Wiki 页面找到匹配行：{ch.get('raw_subtask', tid)}")
        else:
            failed_msgs.append(f"Wiki 页面存在重复同名行，为安全跳过：{ch.get('raw_subtask', tid)}")

    # 自动检查本页本人已填完成日期（如之前同步过日期但漏标绿色）的行，顺带补齐整行绿色高亮
    repaired_count = 0
    if auto_fix_green:
        for r in parsed_rows:
            key = (int(r["abs_start"]), int(r["abs_end"]))
            if key in row_edits:
                continue
            done_txt = str(r["done_text"]).strip()
            if done_txt and (
                classify_status(done_txt) == "done"
                or extract_date_from_text(done_txt, dt.date.today()) is not None
            ):
                orig_tr = str(r["tr_str"])
                fixed_tr = _build_patched_tr(
                    orig_tr,
                    r["td_matches"],  # type: ignore[arg-type]
                    int(r["done_phys_idx"]),
                    new_done=True,
                    new_inner=None,
                )
                if fixed_tr != orig_tr:
                    row_edits[key] = fixed_tr
                    repaired_count += 1

    if not row_edits:
        return storage_html, synced_ids, failed_msgs, 0

    # 按区间从后往前无损替换
    updated = storage_html
    for (s, e), rep in sorted(row_edits.items(), key=lambda x: x[0][0], reverse=True):
        updated = updated[:s] + rep + updated[e:]
    return updated, synced_ids, failed_msgs, repaired_count


def sync_local_progress_to_wiki(cfg: Config, ref_today: dt.date, page_id: Optional[str] = None) -> Dict[str, object]:
    overrides = load_local_progress()
    by_page: Dict[str, List[Dict[str, object]]] = {}
    for tid, ov in overrides.items():
        pid = str(ov.get("page_id", "")).strip()
        if not pid:
            continue
        if page_id and pid != page_id:
            continue
        # 多端任务仅勾选了部分端时 sync_ready=False，暂不整行写回 Wiki 避免误报整行自测通过
        if ov.get("sync_ready") is False:
            continue
        item = dict(ov)
        item["task_id"] = tid
        by_page.setdefault(pid, []).append(item)

    # 若指定了 page_id（如右键或按钮手动触发同步），即使本地无新勾选也允许巡检补齐该页本人漏标绿的已完成行
    if not by_page and page_id:
        by_page[page_id] = []

    if not by_page:
        state = build_app_state(cfg, ref_today)
        state["sync_message"] = "当前迭代没有待同步的本地变更。"
        return state

    client = ConfluenceClient(cfg)
    total_synced = 0
    total_repaired = 0
    errors: List[str] = []

    for pid, changes in by_page.items():
        try:
            page = client.get_json(f"/rest/api/content/{pid}?expand=body.storage,version,space")
            cur_ver = int((page.get("version") or {}).get("number", 0))
            title = str(page.get("title", ""))
            storage_val = str(((page.get("body") or {}).get("storage") or {}).get("value", ""))
            new_storage, synced_ids, fail_msgs, repaired_cnt = patch_storage_done_dates(
                storage_val, cfg.wiki_owner_keywords, changes, auto_fix_green=True
            )
            errors.extend(fail_msgs)
            if (synced_ids or repaired_cnt > 0) and new_storage != storage_val:
                msg_parts: List[str] = []
                if synced_ids:
                    msg_parts.append(f"同步 {len(synced_ids)} 项任务自测完成进度")
                if repaired_cnt > 0:
                    msg_parts.append(f"补齐 {repaired_cnt} 行绿色完成高亮")
                payload = {
                    "id": pid,
                    "type": "page",
                    "title": title,
                    "version": {
                        "number": cur_ver + 1,
                        "minorEdit": True,
                        "message": "SprintBar " + "，".join(msg_parts),
                    },
                    "body": {
                        "storage": {
                            "value": new_storage,
                            "representation": "storage",
                        }
                    },
                }
                client.put_json(f"/rest/api/content/{pid}", payload)
                for sid in synced_ids:
                    overrides.pop(sid, None)
                total_synced += len(synced_ids)
                total_repaired += repaired_cnt
            elif synced_ids:
                # Wiki 上已经是相同状态，直接清理本地多余覆盖记录
                for sid in synced_ids:
                    overrides.pop(sid, None)
        except Exception as exc:
            errors.append(str(exc))

    save_local_progress(overrides)
    state = build_app_state(cfg, ref_today)
    if errors:
        state["sync_error"] = "；".join(errors)
    if total_synced > 0 and total_repaired > 0:
        state["sync_message"] = f"已同步 {total_synced} 项进度到 Wiki，并自动补齐 {total_repaired} 行绿色标记。"
    elif total_synced > 0:
        state["sync_message"] = f"已安全同步 {total_synced} 项进度并标绿到百联 Wiki。"
    elif total_repaired > 0:
        state["sync_message"] = f"已将 Wiki 上 {total_repaired} 项已完成任务行补齐绿色标记。"
    elif not errors:
        state["sync_message"] = "Wiki 已是最新状态，无需重复写入。"
    return state


def build_report_json(
    cfg: Config,
    now: dt.datetime,
    days: int,
    no_wiki: bool = False,
    save_file: bool = True,
) -> Dict[str, object]:
    since_dt = now - dt.timedelta(days=days)
    since_date = (now - dt.timedelta(days=max(0, days - 1))).date()
    commits, scanned_repos = collect_git_commits(cfg, since_dt, now)
    groups = aggregate_commits(commits)
    known_tickets = {g.ticket_id for g in groups if g.ticket_id}

    if no_wiki:
        wiki_res = WikiFetchResult(ok=False, error="已跳过百联 Wiki")
    else:
        wiki_res = fetch_wiki_tasks(cfg, known_tickets, now.date())
        if wiki_res.ok:
            # 联动 SprintBar 本地勾选进度（并把多端同行任务拆成按端独立条目）
            wiki_res.tasks = apply_local_overrides_to_tasks(wiki_res.tasks, now.date())

    completed_items, next_week_items = build_report_sections(groups, wiki_res, now.date(), since_date=since_date)
    report_md = render_markdown(since_date, now.date(), completed_items, next_week_items)

    saved_path = ""
    if save_file:
        cfg.report_dir.mkdir(parents=True, exist_ok=True)
        out_file = cfg.report_dir / f"weekly_report_{now.date().isoformat()}.md"
        out_file.write_text(report_md, encoding="utf-8")
        (cfg.report_dir / "latest.md").write_text(report_md, encoding="utf-8")
        saved_path = str(out_file)

    return {
        "ok": True,
        "period": f"{since_date.isoformat()} ~ {now.date().isoformat()}",
        "days": days,
        "markdown": report_md,
        "completed_items": completed_items,
        "next_week_items": next_week_items,
        "repo_count": len(scanned_repos),
        "commit_count": len(commits),
        "wiki_ok": wiki_res.ok,
        "wiki_title": wiki_res.page_title,
        "wiki_task_count": len(wiki_res.tasks),
        "warning": "" if wiki_res.ok else wiki_res.error,
        "report_path": saved_path,
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
    }


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="weekly-report",
        description="自动采集最近一周 Git 提交并对照百联 Wiki 迭代任务清单生成周报。",
    )
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH, help="配置文件路径")
    parser.add_argument("--days", type=int, default=None, help="统计最近 N 天的 Git 提交（默认读取配置，一般为 7）")
    parser.add_argument("--since", type=str, default=None, help="自定义起始日期（格式 YYYY-MM-DD）")
    parser.add_argument("--no-wiki", action="store_true", help="跳过百联 Wiki，仅按本周 Git 提交生成")
    parser.add_argument("--show", action="store_true", help="直接展示最近一次已生成的周报内容")
    parser.add_argument("--copy", action="store_true", help="将生成的周报内容复制到剪贴板")
    parser.add_argument("--no-save", action="store_true", help="仅终端打印，不写入本地 Markdown 文件")
    parser.add_argument("--scheduled", action="store_true", help="定时任务模式（保存文件并在完成后弹 macOS 通知）")
    parser.add_argument("--init", action="store_true", help="交互式配置百联 Wiki PAT 并测试连接")
    parser.add_argument("--inspect-wiki", action="store_true", help="诊断打印 Wiki 页面表格结构与命中任务")
    # 供 SprintBar 菜单栏应用调用的 JSON 接口参数
    parser.add_argument("--json-state", action="store_true", help="输出当前迭代任务与本地进度 JSON")
    parser.add_argument("--cache-only", action="store_true", help="配合 --json-state 使用，仅读本地缓存不联网")
    parser.add_argument("--toggle-local", type=str, default=None, help="仅在本地切换指定 task_id 的完成勾选状态")
    parser.add_argument("--discard-local", action="store_true", help="撤销未同步到 Wiki 的本地勾选变更")
    parser.add_argument("--sync-wiki", action="store_true", help="将本地勾选的进度安全同步写回百联 Wiki")
    parser.add_argument("--page-id", type=str, default=None, help="限定 --sync-wiki / --discard-local 作用的页面 ID")
    parser.add_argument("--json-report", action="store_true", help="生成周报并输出结构化 JSON")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    if args.init:
        return run_init_wizard(args.config)

    cfg = load_config(args.config)
    now = dt.datetime.now()

    if args.json_state:
        state = build_app_state(cfg, now.date(), use_cache_only=args.cache_only)
        print(json.dumps(state, ensure_ascii=False))
        return 0

    if args.toggle_local:
        state = toggle_local_task(cfg, args.toggle_local, now.date())
        print(json.dumps(state, ensure_ascii=False))
        return 0 if state.get("ok", False) else 1

    if args.discard_local:
        state = discard_local_changes(cfg, now.date(), page_id=args.page_id)
        print(json.dumps(state, ensure_ascii=False))
        return 0

    if args.sync_wiki:
        state = sync_local_progress_to_wiki(cfg, now.date(), page_id=args.page_id)
        print(json.dumps(state, ensure_ascii=False))
        return 0 if not state.get("sync_error") else 1

    if args.json_report:
        days = args.days if args.days is not None else cfg.report_days
        payload = build_report_json(cfg, now, days=days, no_wiki=args.no_wiki, save_file=not args.no_save)
        print(json.dumps(payload, ensure_ascii=False))
        return 0

    if args.inspect_wiki:
        return run_inspect_wiki(cfg)

    latest_path = cfg.report_dir / "latest.md"
    if args.show:
        if not latest_path.exists():
            print("尚未找到历史周报文件，正在为你实时生成...\n", file=sys.stderr)
        else:
            content = latest_path.read_text(encoding="utf-8")
            print(content, end="")
            if args.copy and copy_to_clipboard(content):
                print("\n[已复制到剪贴板]", file=sys.stderr)
            return 0

    days = args.days if args.days is not None else cfg.report_days
    if args.since:
        try:
            since_date = dt.date.fromisoformat(args.since)
        except ValueError:
            print(f"错误：--since 日期格式应为 YYYY-MM-DD，当前值：{args.since}", file=sys.stderr)
            return 2
        since_dt = dt.datetime.combine(since_date, dt.time.min)
    else:
        since_dt = now - dt.timedelta(days=days)
        since_date = (now - dt.timedelta(days=max(0, days - 1))).date()

    commits, scanned_repos = collect_git_commits(cfg, since_dt, now)
    groups = aggregate_commits(commits)
    known_tickets = {g.ticket_id for g in groups if g.ticket_id}

    if args.no_wiki:
        wiki_res = WikiFetchResult(ok=False, error="已指定 --no-wiki，跳过 Wiki 读取。")
    else:
        wiki_res = fetch_wiki_tasks(cfg, known_tickets, now.date())
        if wiki_res.ok:
            wiki_res.tasks = apply_local_overrides_to_tasks(wiki_res.tasks, now.date())

    completed_items, next_week_items = build_report_sections(groups, wiki_res, now.date(), since_date=since_date)
    report_md = render_markdown(since_date, now.date(), completed_items, next_week_items)

    saved_file: Optional[Path] = None
    if not args.no_save:
        cfg.report_dir.mkdir(parents=True, exist_ok=True)
        saved_file = cfg.report_dir / f"weekly_report_{now.date().isoformat()}.md"
        saved_file.write_text(report_md, encoding="utf-8")
        latest_path.write_text(report_md, encoding="utf-8")

    print(report_md, end="")

    # 摘要与提醒统一写到 stderr，方便 `weekly-report | pbcopy` 时保持 stdout 纯净
    print(
        f"\n[周报助手] 已扫描 {len(scanned_repos)} 个仓库（{', '.join(scanned_repos)}），"
        f"匹配提交 {len(commits)} 条，聚合为 {len(groups)} 项工作。",
        file=sys.stderr,
    )
    if wiki_res.ok:
        print(
            f"[周报助手] 已同步百联 Wiki《{wiki_res.page_title}》，命中本人近期任务 {len(wiki_res.tasks)} 条。",
            file=sys.stderr,
        )
    else:
        print(f"[周报助手] Wiki 提示：{wiki_res.error}", file=sys.stderr)

    if saved_file:
        print(f"[周报助手] 已保存：{saved_file}", file=sys.stderr)

    if args.copy and copy_to_clipboard(report_md):
        print("[周报助手] 周报正文已复制到剪贴板。", file=sys.stderr)

    if args.scheduled and cfg.notify_on_schedule:
        wiki_note = f"同步 Wiki 任务 {len(wiki_res.tasks)} 条" if wiki_res.ok else "仅 Git 汇总（Wiki 未同步）"
        send_macos_notification(
            title="周报已自动生成",
            subtitle=now.date().isoformat(),
            message=f"本周 {len(completed_items)} 项、下周 {len(next_week_items)} 项（{wiki_note}），终端运行 weekly-report --show 查看",
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
