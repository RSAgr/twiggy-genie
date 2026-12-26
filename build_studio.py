"""Bundle the silent 107-second Twiggy walkthrough and its timed voice studio."""

from base64 import b64encode
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if __name__ == "__main__":
    film = (ROOT.parent / "Twiggy-walkthrough.mp4").read_bytes()
    template = (ROOT / "voice-studio.html").read_text(encoding="utf-8")
    if film[4:8] != b"ftyp" or template.count("__MOVIE__") != 1:
        raise ValueError("Expected the Twiggy MP4 and a single movie placeholder.")
    target = ROOT.parent / "Twiggy Voice Studio.html"
    target.write_text(
        template.replace("__MOVIE__", b64encode(film).decode("ascii")), encoding="utf-8"
    )
    print(target)
