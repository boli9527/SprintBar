#!/usr/bin/swift
import AppKit
import CoreGraphics
import Foundation

// 使用 CoreGraphics 绘制精致的 macOS 圆角渐变清单图标，供 iconutil 打包为 AppIcon.icns
guard CommandLine.arguments.count >= 2 else {
    fputs("Usage: make_icon.swift <output_png_1024>\n", stderr)
    exit(1)
}
let outPath = CommandLine.arguments[1]
let size = 1024
let colorSpace = CGColorSpaceCreateDeviceRGB()
guard let ctx = CGContext(
    data: nil,
    width: size,
    height: size,
    bitsPerComponent: 8,
    bytesPerRow: 0,
    space: colorSpace,
    bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
) else {
    exit(1)
}

let rect = CGRect(x: 0, y: 0, width: size, height: size)
let inset: CGFloat = 86
let cardRect = rect.insetBy(dx: inset, dy: inset)
let cornerRadius: CGFloat = 195

// 柔和投影
ctx.saveGState()
ctx.setShadow(offset: CGSize(width: 0, height: -18), blur: 36, color: CGColor(red: 0.03, green: 0.12, blue: 0.28, alpha: 0.28))
let bgPath = CGPath(roundedRect: cardRect, cornerWidth: cornerRadius, cornerHeight: cornerRadius, transform: nil)
ctx.addPath(bgPath)
ctx.setFillColor(CGColor(red: 0.11, green: 0.43, blue: 0.96, alpha: 1.0))
ctx.fillPath()
ctx.restoreGState()

// 主背景深蓝到青蓝渐变（类似现代 macOS 工具风格）
ctx.saveGState()
ctx.addPath(bgPath)
ctx.clip()
let gradColors = [
    CGColor(red: 0.08, green: 0.25, blue: 0.72, alpha: 1.0),
    CGColor(red: 0.12, green: 0.56, blue: 0.96, alpha: 1.0),
    CGColor(red: 0.09, green: 0.78, blue: 0.84, alpha: 1.0),
] as CFArray
let locations: [CGFloat] = [0.0, 0.58, 1.0]
if let grad = CGGradient(colorsSpace: colorSpace, colors: gradColors, locations: locations) {
    ctx.drawLinearGradient(
        grad,
        start: CGPoint(x: cardRect.minX, y: cardRect.minY),
        end: CGPoint(x: cardRect.maxX, y: cardRect.maxY),
        options: []
    )
}
// 顶部高光光泽
let glossRect = CGRect(x: cardRect.minX - 60, y: cardRect.midY + 40, width: cardRect.width + 120, height: cardRect.height * 0.65)
ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.08))
ctx.fillEllipse(in: glossRect)
ctx.restoreGState()

// 三条清单进度行 + 左侧勾选圆环/实心绿勾
func drawRow(y: CGFloat, checked: Bool, barWidth: CGFloat) {
    let circleCenter = CGPoint(x: 295, y: y)
    let r: CGFloat = 54
    let circleRect = CGRect(x: circleCenter.x - r, y: circleCenter.y - r, width: r * 2, height: r * 2)

    if checked {
        ctx.setFillColor(CGColor(red: 0.22, green: 0.92, blue: 0.62, alpha: 1.0))
        ctx.fillEllipse(in: circleRect)
        ctx.setStrokeColor(CGColor(red: 0.05, green: 0.22, blue: 0.35, alpha: 1.0))
        ctx.setLineWidth(18)
        ctx.setLineCap(.round)
        ctx.setLineJoin(.round)
        ctx.beginPath()
        ctx.move(to: CGPoint(x: circleCenter.x - 24, y: circleCenter.y + 2))
        ctx.addLine(to: CGPoint(x: circleCenter.x - 6, y: circleCenter.y - 18))
        ctx.addLine(to: CGPoint(x: circleCenter.x + 28, y: circleCenter.y + 20))
        ctx.strokePath()
    } else {
        ctx.setStrokeColor(CGColor(red: 1, green: 1, blue: 1, alpha: 0.88))
        ctx.setLineWidth(16)
        ctx.strokeEllipse(in: circleRect.insetBy(dx: 8, dy: 8))
    }

    let barRect = CGRect(x: 398, y: y - 28, width: barWidth, height: 56)
    let barPath = CGPath(roundedRect: barRect, cornerWidth: 28, cornerHeight: 28, transform: nil)
    ctx.addPath(barPath)
    ctx.setFillColor(CGColor(red: 1, green: 1, blue: 1, alpha: checked ? 0.94 : 0.52))
    ctx.fillPath()
}

drawRow(y: 690, checked: true, barWidth: 380)
drawRow(y: 512, checked: true, barWidth: 325)
drawRow(y: 334, checked: false, barWidth: 260)

// 底部进度条
let trackRect = CGRect(x: 240, y: 182, width: 544, height: 34)
let trackPath = CGPath(roundedRect: trackRect, cornerWidth: 17, cornerHeight: 17, transform: nil)
ctx.addPath(trackPath)
ctx.setFillColor(CGColor(red: 0, green: 0, blue: 0, alpha: 0.22))
ctx.fillPath()

let fillRect = CGRect(x: 240, y: 182, width: 375, height: 34)
let fillPath = CGPath(roundedRect: fillRect, cornerWidth: 17, cornerHeight: 17, transform: nil)
ctx.addPath(fillPath)
ctx.setFillColor(CGColor(red: 0.22, green: 0.92, blue: 0.62, alpha: 1.0))
ctx.fillPath()

guard let cgImage = ctx.makeImage() else { exit(1) }
let rep = NSBitmapImageRep(cgImage: cgImage)
guard let pngData = rep.representation(using: .png, properties: [:]) else { exit(1) }
try pngData.write(to: URL(fileURLWithPath: outPath))
