"""
GONBE Viewer — standalone image viewer for .gonbe and regular image files.
  Mouse wheel = zoom, drag = pan, double-click = fit to window.
  Pass a file path as argument:  py gonbe_viewer.py file.gonbe
"""
import os
import sys
import time
import threading
import importlib.util
import tempfile

import flet as ft
from PIL import Image

_codec_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "gonbe.py")
_spec = importlib.util.spec_from_file_location("gonbe", _codec_path)
_gonbe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_gonbe)
decode_image = _gonbe.decode_image

C_BG = "#0d0d0f"
C_BAR = "#1a1a1e"
C_DIM = "#888890"
C_ACCENT = "#e87b30"

_ph_path = os.path.join(tempfile.gettempdir(), "gonbe_ph.png")
Image.new("RGB", (1, 1), (13, 13, 15)).save(_ph_path)


def _load_image_file(path):
    if path.lower().endswith(".gonbe"):
        with open(path, "rb") as f:
            return decode_image(f.read())
    return Image.open(path)


def main(page: ft.Page):
    page.title = "GONBE Viewer"
    page.bgcolor = C_BG
    page.theme_mode = ft.ThemeMode.DARK
    page.window.width = 1000
    page.window.height = 750
    page.window.resizable = True
    page.padding = 0

    state = {
        "path": None, "img": None,
        "scale": 1.0, "off_x": 0.0, "off_y": 0.0,
        "img_w": 0, "img_h": 0,
    }
    drag = {"sx": 0.0, "sy": 0.0, "ox": 0.0, "oy": 0.0}

    # ── Image: fit=CONTAIN so aspect ratio is preserved.
    #    We put it in a Container with explicit width/height = scaled image size,
    #    positioned via left/top inside a Stack for panning.
    img_ctrl = ft.Image(src=_ph_path, fit=ft.BoxFit.CONTAIN, visible=False,
                        width=1, height=1)
    img_wrapper = ft.Container(content=img_ctrl, left=0, top=0,
                               width=1, height=1)

    # Stack with top-left alignment so left/top on children are absolute
    stack = ft.Stack([img_wrapper], expand=True, alignment=ft.Alignment(-1, -1))
    canvas = ft.Container(content=stack, bgcolor=C_BG, expand=True)

    # Status bar — fixed height, never moves
    info = ft.Text("No file loaded", size=12, color=C_DIM,
                   text_align=ft.TextAlign.CENTER)
    status_bar = ft.Container(
        content=ft.Row([info], alignment=ft.MainAxisAlignment.CENTER),
        bgcolor=C_BAR, padding=ft.Padding(10, 8, 10, 8), height=36)
    loading = ft.ProgressBar(visible=False, color=C_ACCENT, bgcolor="#333338")

    # ── ALL handlers BEFORE GestureDetector ──
    def _apply():
        w = int(state["img_w"] * state["scale"])
        h = int(state["img_h"] * state["scale"])
        img_ctrl.width = w
        img_ctrl.height = h
        img_wrapper.width = w
        img_wrapper.height = h
        # Center + pan offset
        cx = (page.window.width - w) / 2
        cy = (page.window.height - 36 - h) / 2  # 36 = status bar height
        img_wrapper.left = int(cx + state["off_x"])
        img_wrapper.top = int(cy + state["off_y"])
        page.update()

    def _update_info():
        if state["path"]:
            info.value = (f"{os.path.basename(state['path'])}  "
                          f"{state['img_w']}x{state['img_h']}  "
                          f"zoom: {state['scale']*100:.0f}%  |  "
                          f"Wheel=zoom  Drag=pan  Dbl-click=fit")
        page.update()

    def _fit():
        if not state["img_w"]:
            return
        avail_w = page.window.width
        avail_h = page.window.height - 36
        sx = avail_w / state["img_w"]
        sy = avail_h / state["img_h"]
        state["scale"] = min(sx, sy)
        state["off_x"] = 0.0
        state["off_y"] = 0.0
        _apply()
        _update_info()

    def _on_scroll(e):
        if not state["img"]:
            return
        dy = e.scroll_delta.y
        factor = 1.05 if dy > 0 else 1 / 1.05
        state["scale"] = max(0.01, min(40.0, state["scale"] * factor))
        _apply()
        _update_info()

    def _on_pan_start(e):
        drag["sx"] = e.global_position.x
        drag["sy"] = e.global_position.y
        drag["ox"] = state["off_x"]
        drag["oy"] = state["off_y"]

    def _on_pan_update(e):
        if not state["img"]:
            return
        # 1:1 pixel drag — mouse moves exactly as much as the image
        state["off_x"] = drag["ox"] + (e.global_position.x - drag["sx"])
        state["off_y"] = drag["oy"] + (e.global_position.y - drag["sy"])
        _apply()

    def _on_double_tap(e):
        if not state["img"]:
            return
        _fit()

    def _on_resize(e):
        if state["img"]:
            _fit()

    # ── GestureDetector AFTER handlers ──
    gesture = ft.GestureDetector(
        content=canvas,
        on_scroll=_on_scroll,
        on_pan_start=_on_pan_start,
        on_pan_update=_on_pan_update,
        on_double_tap=_on_double_tap,
        mouse_cursor=ft.MouseCursor.MOVE,
        expand=True,
    )
    page.on_resize = _on_resize

    # ── Layout: canvas fills, status bar is fixed at bottom ──
    page.add(
        ft.Column([
            ft.Container(content=gesture, expand=True),
            status_bar,
        ], spacing=0),
    )

    # ── Load file ──
    def load_file(path):
        if not path or not os.path.isfile(path):
            info.value = f"File not found: {path}"
            page.update()
            return
        state["path"] = path
        loading.visible = True
        info.value = f"Loading {os.path.basename(path)}..."
        page.update()

        def _worker():
            try:
                img = _load_image_file(path)
                state["img"] = img
                state["img_w"] = img.size[0]
                state["img_h"] = img.size[1]
                tmp = os.path.join(tempfile.gettempdir(), "gonbe_view_current.png")
                img.save(tmp)

                async def _show():
                    img_ctrl.src = tmp
                    img_ctrl.visible = True
                    loading.visible = False
                    page.update()
                    time.sleep(0.15)
                    _fit()
                page.run_task(_show)
            except Exception as ex:
                async def _err():
                    info.value = f"Error: {ex}"
                    loading.visible = False
                    page.update()
                page.run_task(_err)

        threading.Thread(target=_worker, daemon=True).start()

    # ── Auto-load from argv ──
    startup = None
    if len(sys.argv) > 1:
        candidate = sys.argv[1].strip('"').strip("'")
        if os.path.isfile(candidate):
            startup = candidate

    if startup:
        def _delayed():
            time.sleep(0.5)
            load_file(startup)
        threading.Thread(target=_delayed, daemon=True).start()


if __name__ == "__main__":
    ft.run(main)
