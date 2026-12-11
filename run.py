"""Start OceanMind AI:  python run.py   ->  http://127.0.0.1:8000"""
import os, threading, webbrowser, uvicorn
if __name__ == "__main__":
    os.environ.setdefault("OCEANMIND_AUTOSEED", "1")   # preload synthetic demo data on first launch
    threading.Timer(1.5, lambda: webbrowser.open("http://127.0.0.1:8000")).start()
    uvicorn.run("backend.app.main:app", host="127.0.0.1", port=8000, reload=False)
