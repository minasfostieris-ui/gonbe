"""
GONBE Studio — Flet GUI converter for .gonbe files.

One button: Convert. Auto-detects direction.
  - Image in  -> .gonbe out
  - .gonbe in  -> .png out

Run:
  py gonbe/gonbe_flet.py
"""
import os
import sys
import time
import struct
import threading
import importlib.util
import ctypes
from ctypes import wintypes, c_wchar_p

import flet as ft
import numpy as np
from PIL import Image

# --- import the codec module (CWD-independent) ---
_codec_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gonbe.py")
_spec = importlib.util.spec_from_file_location("gonbe", _codec_path)
_gonbe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gonbe)

encode_image = _gonbe.encode_image
decode_image = _gonbe.decode_image
quality_to_step = _gonbe.quality_to_step
HEADER_FMT = _gonbe.HEADER_FMT
HEADER_SIZE = _gonbe.HEADER_SIZE

# ── Colors ──
C_BG = "#161618"
C_SURFACE = "#1e1e22"
C_SURFACE_HI = "#26262b"
C_BORDER = "#333338"
C_TEXT = "#e8e8e8"
C_TEXT_DIM = "#888890"
C_ACCENT = "#e87b30"
C_ACCENT_DIM = "#b8632a"

# ── Win32 native file dialogs ──
comdlg32 = ctypes.windll.comdlg32
user32 = ctypes.windll.user32

class OPENFILENAMEW(ctypes.Structure):
    _fields_ = [
        ("lStructSize", wintypes.DWORD), ("hwndOwner", wintypes.HWND),
        ("hInstance", wintypes.HINSTANCE), ("lpstrFilter", c_wchar_p),
        ("lpstrCustomFilter", c_wchar_p), ("nMaxCustFilter", wintypes.DWORD),
        ("nFilterIndex", wintypes.DWORD), ("lpstrFile", c_wchar_p),
        ("nMaxFile", wintypes.DWORD), ("lpstrFileTitle", c_wchar_p),
        ("nMaxFileTitle", wintypes.DWORD), ("lpstrInitialDir", c_wchar_p),
        ("lpstrTitle", c_wchar_p), ("Flags", wintypes.DWORD),
        ("nFileOffset", wintypes.WORD), ("nFileExtension", wintypes.WORD),
        ("lpstrDefExt", c_wchar_p), ("lCustData", wintypes.LPARAM),
        ("lpfnHook", wintypes.LPVOID), ("lpTemplateName", c_wchar_p),
        ("pvReserved", wintypes.LPVOID), ("dwReserved", wintypes.DWORD),
        ("FlagsEx", wintypes.DWORD),
    ]

OFN_EXPLORER = 0x00080000
OFN_FILEMUSTEXIST = 0x00001000
OFN_PATHMUSTEXIST = 0x00000800
OFN_OVERWRITEPROMPT = 0x00000002
OFN_NOCHANGEDIR = 0x00000008

def _win32_open_dialog(title, filters):
    filter_str = "".join(f"{n}\0{e}\0" for n, e in filters) + "\0"
    buf = ctypes.create_unicode_buffer(65536)
    ofn = OPENFILENAMEW()
    ofn.hwndOwner = user32.GetForegroundWindow()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = filter_str
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, c_wchar_p)
    ofn.nMaxFile = len(buf)
    ofn.lpstrTitle = title
    ofn.Flags = OFN_EXPLORER | OFN_FILEMUSTEXIST | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR
    if comdlg32.GetOpenFileNameW(ctypes.byref(ofn)):
        return buf.value
    return None

def _win32_save_dialog(title, filters, default_ext, default_name=None):
    filter_str = "".join(f"{n}\0{e}\0" for n, e in filters) + "\0"
    buf = ctypes.create_unicode_buffer(65536)
    if default_name:
        buf.value = default_name
    ofn = OPENFILENAMEW()
    ofn.hwndOwner = user32.GetForegroundWindow()
    ofn.lStructSize = ctypes.sizeof(OPENFILENAMEW)
    ofn.lpstrFilter = filter_str
    ofn.nFilterIndex = 1
    ofn.lpstrFile = ctypes.cast(buf, c_wchar_p)
    ofn.nMaxFile = len(buf)
    ofn.lpstrTitle = title
    ofn.Flags = OFN_EXPLORER | OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR
    ofn.lpstrDefExt = default_ext
    if comdlg32.GetSaveFileNameW(ctypes.byref(ofn)):
        return buf.value
    return None


import tempfile
_thumb_dir = tempfile.mkdtemp(prefix="gonbe_thumb_")
_thumb_counter = [0]

def _img_to_src(img, max_side=400):
    """PIL Image -> temp file path for ft.Image (file paths render reliably
    in Flet desktop, unlike base64 data URIs which can silently not appear)."""
    thumb = img.copy()
    thumb.thumbnail((max_side, max_side), Image.LANCZOS)
    if thumb.mode == "RGBA":
        bg = Image.new("RGBA", thumb.size, (30, 30, 36, 255))
        thumb = Image.alpha_composite(bg, thumb)
    _thumb_counter[0] += 1
    path = os.path.join(_thumb_dir, f"thumb_{_thumb_counter[0]}.png")
    thumb.convert("RGB").save(path, format="PNG")
    return path


def main(page: ft.Page):
    page.title = "GONBE Studio"
    page.bgcolor = C_BG
    page.window.width = 900
    page.window.height = 700
    page.window.resizable = True
    page.theme = ft.Theme(color_scheme=ft.ColorScheme(
        primary=C_ACCENT, on_primary="#ffffff", secondary=C_ACCENT_DIM,
        surface=C_SURFACE, on_surface=C_TEXT,
        surface_container=C_SURFACE_HI, surface_container_high=C_SURFACE_HI,
    ))
    page.theme_mode = ft.ThemeMode.DARK

    state = {"path": None, "is_gonbe": False}

    # ── UI ──
    header = ft.Text("GONBE Studio", size=28, weight=ft.FontWeight.BOLD,
                     color=C_ACCENT)
    subtitle = ft.Text(".gonbe image codec", size=13, color=C_TEXT_DIM)

    path_field = ft.TextField(value="No file selected", read_only=True,
                              expand=True, text_size=13, border_color=C_BORDER,
                              focused_border_color=C_ACCENT, bgcolor=C_SURFACE)
    browse_btn = ft.Button("Browse", icon=ft.Icons.FOLDER_OPEN,
                           on_click=lambda e: _browse(),
                           style=ft.ButtonStyle(bgcolor=C_SURFACE_HI, color=C_TEXT,
                           shape=ft.RoundedRectangleBorder(radius=8)))

    q_slider = ft.Slider(min=1, max=100, value=90, divisions=99, expand=True,
                         active_color=C_ACCENT, inactive_color=C_BORDER,
                         on_change=lambda e: _on_q())
    q_label = ft.Text("90  (lossy, step 3)", size=12, color=C_TEXT_DIM, width=160)
    lossless_check = ft.Checkbox(label="Lossless", value=False,
                                 active_color=C_ACCENT,
                                 on_change=lambda e: _toggle_lossless())

    convert_btn = ft.Button(
        "Convert", icon=ft.Icons.SYNC_ALT,
        on_click=lambda e: _do_convert(),
        style=ft.ButtonStyle(bgcolor=C_ACCENT, color="#ffffff",
                             shape=ft.RoundedRectangleBorder(radius=10),
                             padding=ft.Padding(32, 14, 32, 14)),
    )

    # Preview images — use a real temp file as initial src (src="" crashes Flet)
    _ph = Image.new("RGB", (1, 1), (30, 30, 36))
    _ph_path = os.path.join(_thumb_dir, "placeholder.png")
    _ph.save(_ph_path)
    thumb_orig = ft.Image(src=_ph_path, fit=ft.BoxFit.CONTAIN, height=350, visible=False)
    thumb_result = ft.Image(src=_ph_path, fit=ft.BoxFit.CONTAIN, height=350, visible=False)
    orig_placeholder = ft.Text("Load a file to preview", size=14, color=C_TEXT_DIM,
                               text_align=ft.TextAlign.CENTER)
    result_placeholder = ft.Text("Convert to see result", size=14, color=C_TEXT_DIM,
                                 text_align=ft.TextAlign.CENTER)

    orig_panel = ft.Container(
        content=ft.Column([orig_placeholder, thumb_orig],
                          alignment=ft.MainAxisAlignment.CENTER,
                          horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        expand=True, bgcolor=C_SURFACE, border_radius=12,
        padding=16,
        border=ft.Border(ft.BorderSide(1, C_BORDER), ft.BorderSide(1, C_BORDER),
                         ft.BorderSide(1, C_BORDER), ft.BorderSide(1, C_BORDER)),
    )
    result_panel = ft.Container(
        content=ft.Column([result_placeholder, thumb_result],
                          alignment=ft.MainAxisAlignment.CENTER,
                          horizontal_alignment=ft.CrossAxisAlignment.CENTER),
        expand=True, bgcolor=C_SURFACE, border_radius=12,
        padding=16,
        border=ft.Border(ft.BorderSide(1, C_BORDER), ft.BorderSide(1, C_BORDER),
                         ft.BorderSide(1, C_BORDER), ft.BorderSide(1, C_BORDER)),
    )

    status_text = ft.Text("Ready. Browse for a file to convert.",
                          size=12, color=C_TEXT_DIM)
    progress = ft.ProgressBar(visible=False, color=C_ACCENT, bgcolor=C_BORDER)

    page.add(
        ft.Container(
            content=ft.Column([
                ft.Row([header, subtitle], alignment=ft.MainAxisAlignment.START,
                       vertical_alignment=ft.CrossAxisAlignment.END),
                ft.Divider(height=1, color=C_BORDER),
                ft.Row([path_field, browse_btn]),
                ft.Row([ft.Text("Quality:", size=13, color=C_TEXT),
                        q_slider, q_label, lossless_check]),
                ft.Row([convert_btn], alignment=ft.MainAxisAlignment.CENTER),
                ft.Row([orig_panel, result_panel], expand=True),
                progress,
                status_text,
            ], spacing=10),
            padding=ft.Padding(24, 20, 24, 20),
            expand=True,
        ),
    )

    # ── Auto-load file from command line argument (for double-click open) ──
    startup_file = None
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        startup_file = sys.argv[1]

    def _auto_load():
        if startup_file:
            time.sleep(0.3)  # let UI settle
            async def _do():
                _on_browsed(startup_file)
            page.run_task(_do)
        threading.Thread(target=_auto_load, daemon=True).start()

    # ── Helpers ──
    def _pick_file(on_result, save_mode=False, default_name=None,
                   allowed_exts=None, title="Pick a file"):
        exts = allowed_exts or []
        joined = ";".join(f"*.{e}" for e in exts)
        filters = [(f"Supported ({joined})", joined), ("All files", "*.*")] if joined else [("All files", "*.*")]

        def _worker():
            if save_mode:
                path = _win32_save_dialog(title, filters, exts[0] if exts else "png",
                                           default_name=default_name)
            else:
                path = _win32_open_dialog(title, filters)
            async def _cb(): on_result(path)
            page.run_task(_cb)
        threading.Thread(target=_worker, daemon=True).start()

    def _run_bg(work_fn, done_fn):
        progress.visible = True
        convert_btn.disabled = True
        browse_btn.disabled = True
        page.update()

        def _worker():
            try:
                res = work_fn()
                async def _ok(): done_fn(res, None)
                page.run_task(_ok)
            except Exception as ex:
                async def _err(): done_fn(None, ex)
                page.run_task(_err)
            finally:
                async def _cleanup():
                    progress.visible = False
                    convert_btn.disabled = False
                    browse_btn.disabled = False
                    page.update()
                page.run_task(_cleanup)
        threading.Thread(target=_worker, daemon=True).start()

    def _show_orig_preview(path):
        if state["is_gonbe"]:
            # decode the .gonbe file to show a preview
            orig_placeholder.value = "Decoding preview..."
            orig_placeholder.visible = True
            thumb_orig.visible = False
            page.update()
            def _decode_preview():
                try:
                    with open(path, "rb") as f:
                        data = f.read()
                    img = decode_image(data)
                    async def _show():
                        thumb_orig.src = _img_to_src(img)
                        thumb_orig.visible = True
                        orig_placeholder.visible = False
                        page.update()
                    page.run_task(_show)
                except Exception as ex:
                    async def _err():
                        orig_placeholder.value = f"Cannot decode: {ex}"
                        page.update()
                    page.run_task(_err)
            threading.Thread(target=_decode_preview, daemon=True).start()
        else:
            try:
                img = Image.open(path)
                thumb_orig.src = _img_to_src(img)
                thumb_orig.visible = True
                orig_placeholder.visible = False
            except Exception as ex:
                thumb_orig.visible = False
                orig_placeholder.value = f"Cannot load: {ex}"
                orig_placeholder.visible = True
        page.update()

    def _show_result_preview(img):
        thumb_result.src = _img_to_src(img)
        thumb_result.visible = True
        result_placeholder.visible = False
        page.update()

    # ── Browse ──
    def _browse():
        _pick_file(_on_browsed,
                   allowed_exts=["png", "jpg", "jpeg", "bmp", "tiff", "tif",
                                 "webp", "gif", "gonbe"],
                   title="Pick an image or .gonbe file")

    def _on_browsed(path):
        if not path:
            return
        state["path"] = path
        state["is_gonbe"] = path.lower().endswith(".gonbe")
        path_field.value = path
        thumb_result.visible = False
        result_placeholder.visible = True
        result_placeholder.value = "Convert to see result"

        if state["is_gonbe"]:
            try:
                with open(path, "rb") as f:
                    data = f.read()
                _, _, flags, w, h, _ = struct.unpack_from(HEADER_FMT, data, 0)
                sz = os.path.getsize(path)
                alpha = bool(flags & 0x01)
                lossy = bool(flags & 0x02)
                q = data[HEADER_SIZE]
                status_text.value = (
                    f"{os.path.basename(path)}:  {w}x{h}  "
                    f"alpha={alpha}  {'lossy' if lossy else 'lossless'} q={q}  "
                    f"{sz:,} bytes")
            except Exception as ex:
                status_text.value = f"Cannot read header: {ex}"
        else:
            try:
                img = Image.open(path)
                status_text.value = (
                    f"{os.path.basename(path)}:  {img.size[0]}x{img.size[1]} "
                    f"{img.mode}  raw={len(img.tobytes()):,} bytes")
            except Exception as ex:
                status_text.value = f"Load error: {ex}"

        _show_orig_preview(path)
        page.update()

    def _on_q():
        q = int(q_slider.value)
        step = quality_to_step(q)
        q_label.value = f"{q}  ({'lossless' if q >= 100 else f'lossy, step {step}'})"
        page.update()

    def _toggle_lossless():
        if lossless_check.value:
            q_slider.value = 100
            q_slider.disabled = True
        else:
            q_slider.value = 90
            q_slider.disabled = False
        _on_q()

    # ── Convert (auto-detects direction) ──
    def _do_convert():
        path = state["path"]
        if not path or not os.path.isfile(path):
            status_text.value = "Browse for a file first."
            page.update()
            return

        if state["is_gonbe"]:
            # .gonbe -> PNG
            def _on_save(out_path):
                if not out_path:
                    return
                def work():
                    with open(path, "rb") as f:
                        data = f.read()
                    t0 = time.time()
                    img = decode_image(data)
                    tdec = time.time() - t0
                    img.save(out_path)
                    return {"img": img, "tdec": tdec, "out_path": out_path, "sz": len(data)}
                def done(res, err):
                    if err:
                        status_text.value = f"Decode error: {err}"
                    else:
                        _show_result_preview(res["img"])
                        status_text.value = (
                            f"Decoded -> {os.path.basename(res['out_path'])}  "
                            f"{res['img'].size[0]}x{res['img'].size[1]}  "
                            f"{res['tdec']:.2f}s  (from {res['sz']:,} bytes)")
                    page.update()
                _run_bg(work, done)

            _pick_file(_on_save, save_mode=True,
                       default_name=os.path.splitext(os.path.basename(path))[0] + ".png",
                       allowed_exts=["png"], title="Save PNG as")
        else:
            # Image -> .gonbe
            q = 100 if lossless_check.value else int(q_slider.value)

            def _on_save(out_path):
                if not out_path:
                    return
                def work():
                    img = Image.open(path)
                    t0 = time.time()
                    data = encode_image(img, quality=q)
                    tenc = time.time() - t0
                    with open(out_path, "wb") as f:
                        f.write(data)
                    raw = len(img.tobytes())
                    # For lossy: decode to show honest quality preview.
                    # For lossless: original == decoded, skip the extra decode.
                    if q < 100:
                        preview_img = decode_image(data)
                    else:
                        preview_img = img
                    return {"data": data, "tenc": tenc, "raw": raw,
                            "out_path": out_path, "q": q, "img": preview_img}
                def done(res, err):
                    if err:
                        status_text.value = f"Encode error: {err}"
                    else:
                        sz = len(res["data"])
                        ratio = 100.0 * sz / max(res["raw"], 1)
                        _show_result_preview(res["img"])
                        mode = "lossless" if res["q"] >= 100 else f"lossy q={res['q']}"
                        status_text.value = (
                            f"Encoded -> {os.path.basename(res['out_path'])}  "
                            f"{sz:,} bytes ({ratio:.1f}%)  {mode}  {res['tenc']:.2f}s")
                    page.update()
                _run_bg(work, done)

            _pick_file(_on_save, save_mode=True,
                       default_name=os.path.splitext(os.path.basename(path))[0] + ".gonbe",
                       allowed_exts=["gonbe"], title="Save .gonbe as")


if __name__ == "__main__":
    ft.run(main)
