"""Mapped native-input test host for the actual V3 window, with isolated preferences."""

import argparse
import json
from pathlib import Path
import sys
import time
import tkinter as tk

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
from lulu_pet.displays import enable_dpi_awareness
from lulu_pet.pet_window import PetWindow
from lulu_pet.tray_bridge import TrayBridge


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--lifetime-ms",type=int,default=600000)
    args=parser.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    enable_dpi_awareness()
    root=tk.Tk()
    assets=Path(__file__).resolve().parents[1]/"assets/lulu"
    window=PetWindow(root,assets)
    root.overrideredirect(False)
    root.wm_attributes("-transparentcolor","")
    root.title("Lulu V3 QA")
    root.geometry("+650+360")
    window.tray=TrayBridge(assets/"idle/frame_001.png")
    window.tray.start()
    log=args.output/"events.jsonl"
    def write(kind,**fields):
        with log.open("a",encoding="utf-8") as output:
            output.write(json.dumps({"kind":kind,"at":time.monotonic(),**fields})+"\n")
    original=window._show_current_frame
    previous=None
    def render():
        nonlocal previous
        original()
        current=(window.companion.action.value,window.drag_active,window.pet_toss is not None,
                 window.fetch_game.phase.value if window.fetch_game else "none",window.size_percent,
                 window.allow_throw,window.hidden)
        if current!=previous:
            previous=current
            write("state",action=current[0],dragging=current[1],throwing=current[2],game=current[3],
                  size=current[4],allow_throw=current[5],hidden=current[6],
                  position=[root.winfo_x(),root.winfo_y()],scale=window.render_scale)
    window._show_current_frame=render
    for name in ("<ButtonPress-1>","<B1-Motion>","<ButtonRelease-1>"):
        window.label.bind(name,lambda event:write("input",event=str(event.type),
                          point=[event.x_root,event.y_root],dragging=window.drag_active,
                          **window.capture_diagnostics()),add="+")
    root.after(300,lambda:write("ready",tray=bool(window.tray.icon.visible),
                               size=[root.winfo_width(),root.winfo_height()]))
    root.after(args.lifetime_ms,window.close)
    root.mainloop()


if __name__=="__main__":main()
