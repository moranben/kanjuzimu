# -*- coding: utf-8 -*-
"""生成产品图标：深色圆角底 + 字幕横线，输出多尺寸 ico。

不依赖 Qt/PIL，用 numpy 做超采样抗锯齿后内嵌 PNG 写入 ICO。
"""

import os
import struct
import sys
import zlib

import numpy as np

SIZES = (16, 24, 32, 48, 64, 128, 256)
SUPER = 4  # 每像素超采样倍数

BG = (0x16, 0x1B, 0x22)
BORDER = (0x3D, 0x48, 0x54)
WHITE = (0xFF, 0xFF, 0xFF)
CYAN = (0x4F, 0xD1, 0xC5)
GREY = (0x5A, 0x65, 0x72)


def rrect(h, w, x0, y0, rw, rh, rad):
    """圆角矩形的覆盖度掩码（0~1），用于叠加。"""
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32) + 0.5
    dx = np.abs(xs - (x0 + rw / 2)) - (rw / 2 - rad)
    dy = np.abs(ys - (y0 + rh / 2)) - (rh / 2 - rad)
    dist = np.sqrt(np.maximum(dx, 0) ** 2 + np.maximum(dy, 0) ** 2) - rad
    # 内部 dist<0；外部 dist>0，按 1 像素过渡带做柔边
    return np.clip(0.5 - dist, 0.0, 1.0)


def paint(canvas, mask, color):
    """把纯色按掩码 alpha 合成到画布上。"""
    a = mask[..., None]
    rgb = np.array(color, dtype=np.float32) / 255.0
    canvas[..., :3] = canvas[..., :3] * (1 - a) + rgb * a
    canvas[..., 3] = canvas[..., 3] * (1 - mask) + mask


def render(size):
    """渲染单个尺寸，返回 RGBA uint8 数组。"""
    s = size * SUPER
    canvas = np.zeros((s, s, 4), dtype=np.float32)

    # 底板
    paint(canvas, rrect(s, s, 0, 0, s, s, s * 0.22), BG)

    # 描边：外框减去内框
    outer = rrect(s, s, 0, 0, s, s, s * 0.22)
    bw = max(1.0, s * 0.025)
    inner = rrect(s, s, bw, bw, s - 2 * bw, s - 2 * bw, s * 0.22)
    paint(canvas, np.clip(outer - inner, 0, 1), BORDER)

    bar_h = max(1.5, s * 0.085)
    x0 = s * 0.20
    # 原文行
    paint(canvas, rrect(s, s, x0, s * 0.33, s * 0.60, bar_h, bar_h / 2), WHITE)
    # 译文行
    paint(canvas, rrect(s, s, x0, s * 0.33 + s * 0.18,
                        s * 0.44, bar_h * 1.25, bar_h * 0.6), CYAN)
    # 底部控制条
    small_h = max(1.0, s * 0.045)
    paint(canvas, rrect(s, s, x0, s * 0.72, s * 0.26, small_h, small_h / 2), GREY)

    # 超采样降采样
    block = canvas.reshape(size, SUPER, size, SUPER, 4).mean(axis=(1, 3))
    return np.clip(block * 255.0 + 0.5, 0, 255).astype(np.uint8)


def png_bytes(rgba):
    """把 RGBA 数组编码成 PNG 字节串。"""
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def write_ico(path):
    """组装多尺寸 ICO（内嵌 PNG，Windows Vista 以上原生支持）。"""
    images = [(size, png_bytes(render(size))) for size in SIZES]

    header = struct.pack("<HHH", 0, 1, len(images))
    entries = b""
    offset = 6 + 16 * len(images)
    payload = b""
    for size, data in images:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
        payload += data

    with open(path, "wb") as fp:
        fp.write(header + entries + payload)
    print("图标已生成: {} ({:.1f} KB, {} 个尺寸)".format(
        path, os.path.getsize(path) / 1024, len(images)))


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "app.ico"
    write_ico(target)
