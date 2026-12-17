#!/usr/bin/env python3
"""Finds text in an emulator screenshot, so the probe can tap Slint's labels.

Slint draws its own widgets, so uiautomator sees no labels. Tesseract reads
them from the screenshot instead.

ocr.py lines IMG            every OCR line as "top bottom left right text"
ocr.py find IMG PHRASE [N]  centre "x y" of the Nth match from the top (-1 is
                            the last one)
ocr.py box IMG PHRASE [N]   "left top right bottom" of that match
ocr.py diag IMG             the first word of four or more letters in the error
                            box, which is the only light red area of the
                            screen, as "x y left top right bottom word"
ocr.py menu IMG [MAXY]      the text menu entries it can read, with centres,
                            above MAXY when given
ocr.py keyboard IMG         exits 0 when the soft keyboard covers the screen
ocr.py boxrows IMG          "top bottom" of the error box
ocr.py diaglast IMG         "x y word" of a word on the error box's last line
ocr.py below IMG PHRASE     the text of the line under the first match
ocr.py popups WINDOWS       the app's popup windows in a `dumpsys window
                            windows` file: the selection handles and the menu
ocr.py scroll IMG IMG       how far the error box and the handles moved between
                            two screenshots, from their window files
ocr.py fieldtext IMG LABEL [SCALE]  the text in the field under LABEL
ocr.py imehide IMG          centre "x y" of the keyboard's hide button at the
                            left of the navigation bar, which shows only
                            while the keyboard does
"""
import os
import re
import subprocess
import sys


def tesseract(img, cache):
    if not os.path.exists(cache):
        try:
            output = subprocess.run(
                ["tesseract", img, "stdout", "--psm", "11", "tsv"],
                capture_output=True,
                text=True,
                check=False,
            ).stdout
        except FileNotFoundError:
            return []
        with open(cache, "w") as f:
            f.write(output)
    return read_tsv(cache)


def words(img):
    found = tesseract(img, img + ".tsv")
    # Tesseract misses light text on a filled button, which reads as dark
    # text once the image is inverted.
    inverted = img + ".inv.png"
    if not os.path.exists(inverted):
        try:
            from PIL import Image, ImageOps

            ImageOps.invert(Image.open(img).convert("L")).save(inverted)
        except Exception:
            return found
    for w in tesseract(inverted, inverted + ".tsv"):
        cx, cy = (w["l"] + w["r"]) / 2, (w["t"] + w["b"]) / 2
        if not any(o["l"] <= cx <= o["r"] and o["t"] <= cy <= o["b"] for o in found):
            found.append(w)
    return found


def read_tsv(cache):
    found = []
    with open(cache) as f:
        header = f.readline().rstrip("\n").split("\t")
        for row in f:
            cols = row.rstrip("\n").split("\t")
            if len(cols) != len(header):
                continue
            rec = dict(zip(header, cols))
            text = rec["text"].strip()
            if not text or float(rec["conf"]) < 0:
                continue
            left, top = int(rec["left"]), int(rec["top"])
            found.append(
                {
                    "text": text,
                    "l": left,
                    "t": top,
                    "r": left + int(rec["width"]),
                    "b": top + int(rec["height"]),
                }
            )
    return found


def lines(img):
    result = []
    for w in sorted(words(img), key=lambda w: (w["t"] + w["b"]) / 2):
        cy = (w["t"] + w["b"]) / 2
        for line in result:
            height = max(w["b"] - w["t"], line["b"] - line["t"])
            if abs(cy - (line["t"] + line["b"]) / 2) < height * 0.5:
                line["words"].append(w)
                line["t"] = min(line["t"], w["t"])
                line["b"] = max(line["b"], w["b"])
                break
        else:
            result.append({"t": w["t"], "b": w["b"], "words": [w]})
    for line in result:
        line["words"].sort(key=lambda w: w["l"])
    result.sort(key=lambda line: line["t"])
    return result


def norm(text):
    return re.sub(r"[^a-z0-9@.]+", "", text.lower()).strip(".")


def close(a, b):
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or abs(len(a) - len(b)) > 1:
        return False
    # One edit apart, for OCR slips in long words.
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] <= 1


def matches(img, phrase):
    wanted = [norm(p) for p in phrase.split() if norm(p)]
    found = []
    for line in lines(img):
        ws = line["words"]
        for i in range(len(ws) - len(wanted) + 1):
            if all(close(norm(ws[i + k]["text"]), wanted[k]) for k in range(len(wanted))):
                part = ws[i : i + len(wanted)]
                found.append(
                    (
                        min(w["l"] for w in part),
                        min(w["t"] for w in part),
                        max(w["r"] for w in part),
                        max(w["b"] for w in part),
                    )
                )
    return found


def pick(img, phrase, n):
    found = matches(img, phrase)
    if not found:
        return None
    index = n - 1 if n > 0 else n
    if index >= len(found) or index < -len(found):
        return None
    return found[index]


def light_red_rows(img):
    from PIL import Image

    image = Image.open(img).convert("RGB")
    width, height = image.size
    px = image.load()
    rows = []
    for y in range(height):
        count = 0
        for x in range(0, width, 4):
            r, g, b = px[x, y]
            if r >= 215 and g >= 185 and b >= 185 and r - g >= 7 and r - b >= 7:
                count += 1
        rows.append(count * 4 > 0.4 * width)
    # Lines of text cut the tint into bands, so bridge gaps up to 80 rows and
    # keep the group with the most tinted rows.
    best, best_hits = (0, 0), 0
    start = last = None
    hits = 0
    for y, hit in enumerate(rows):
        if not hit:
            continue
        if last is not None and y - last > 80:
            if hits > best_hits:
                best, best_hits = (start, last + 1), hits
            start, hits = None, 0
        if start is None:
            start = y
        last = y
        hits += 1
    if start is not None and hits > best_hits:
        best = (start, last + 1)
    return best


def diag(img):
    top, bottom = light_red_rows(img)
    if bottom - top < 20:
        return None
    for line in lines(img):
        cy = (line["t"] + line["b"]) / 2
        if not top <= cy <= bottom:
            continue
        for w in line["words"]:
            if len(re.sub(r"[^A-Za-z]", "", w["text"])) >= 4:
                x, y = (w["l"] + w["r"]) // 2, (w["t"] + w["b"]) // 2
                return f"{x} {y} {w['l']} {w['t']} {w['r']} {w['b']} {w['text']}"
    # Nothing readable: aim at the start of the box's first text line.
    return f"200 {top + 40} 150 {top + 20} 250 {top + 60} ?"


def menu(img, max_y=None):
    entries = []
    for label in ("Cut", "Copy", "Paste", "Select all", "Share"):
        for left, top, right, bottom in matches(img, label):
            if max_y is not None and (top + bottom) // 2 > max_y:
                continue
            entries.append(f"{label}@{(left + right) // 2},{(top + bottom) // 2}")
    return " ".join(entries) if entries else "none"


def diag_last(img):
    top, bottom = light_red_rows(img)
    if bottom - top < 20:
        return None
    inside = [
        line for line in lines(img) if top <= (line["t"] + line["b"]) / 2 <= bottom
    ]
    for line in reversed(inside):
        for w in line["words"]:
            if len(re.sub(r"[^A-Za-z]", "", w["text"])) >= 4:
                x, y = (w["l"] + w["r"]) // 2, (w["t"] + w["b"]) // 2
                return f"{x} {y} {w['text']}"
    return None


def below(img, phrase):
    found = pick(img, phrase, 1)
    if found is None:
        return None
    bottom = found[3]
    for line in lines(img):
        if bottom < line["t"] <= bottom + 250:
            return " ".join(w["text"] for w in line["words"])
    return ""


def windows_file(img):
    return img[: -len(".png")] + ".windows.txt"


def popups(path, package="com.flectar.mail"):
    """The app's popup windows that are on screen, as (kind, l, t, r, b)."""
    try:
        text = open(path, errors="replace").read()
    except OSError:
        return None
    blocks = re.split(r"\n(?=\s*Window #\d+ )", text)
    found = []
    for block in blocks:
        head = re.match(r"\s*Window #\d+ Window\{\S+ \S+ ([^}]*)\}", block)
        if not head or not head.group(1).startswith("PopupWindow"):
            continue
        if f"package={package}" not in block:
            continue
        if re.search(r"isOnScreen=false|isVisible=false", block):
            continue
        frame = re.search(r"\bframe=\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", block)
        if not frame:
            frame = re.search(r"mFrame=\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", block)
        if not frame:
            continue
        l, t, r, b = (int(v) for v in frame.groups())
        kind = "handle" if r - l <= 160 and b - t <= 160 else "panel"
        found.append((kind, l, t, r, b))
    found.sort(key=lambda p: (p[0], p[1], p[2]))
    return found


def describe_popups(path):
    found = popups(path)
    if found is None:
        return "popups unknown"
    handles = [p for p in found if p[0] == "handle"]
    panels = [p for p in found if p[0] == "panel"]
    parts = [f"{k}@{l},{t}-{r},{b}" for k, l, t, r, b in found]
    return f"handles={len(handles)} panels={len(panels)}" + (
        " " + " ".join(parts) if parts else ""
    )


def last_tinted_row(img):
    # The box's bottom edge, which no selection, handle or menu covers.
    from PIL import Image

    image = Image.open(img).convert("RGB")
    width, height = image.size
    px = image.load()
    for y in range(height - 1, -1, -1):
        count = 0
        for x in range(0, width, 4):
            r, g, b = px[x, y]
            if r >= 215 and g >= 185 and b >= 185 and r - g >= 7 and r - b >= 7:
                count += 1
        if count * 4 > 0.4 * width:
            return y
    return None


def field_text(img, label, scale=262):
    """Reads the field under LABEL from a crop inside its border, where the
    focus ring doesn't hide the text from Tesseract."""
    found = pick(img, label, 1)
    if found is None:
        return None
    from PIL import Image, ImageOps

    image = Image.open(img).convert("L")
    width = image.size[0]
    lp = scale / 100
    box = (int(30 * lp), int(found[3] + 12 * lp), int(width - 30 * lp), int(found[3] + 40 * lp))
    texts = []
    for i, crop in enumerate((image.crop(box), ImageOps.invert(image.crop(box)))):
        path = f"{img}.field{i}.png"
        crop.save(path)
        try:
            out = subprocess.run(
                ["tesseract", path, "stdout", "--psm", "7"],
                capture_output=True,
                text=True,
                check=False,
            ).stdout.strip()
        except FileNotFoundError:
            out = ""
        if out:
            texts.append(out)
    return " | ".join(texts)


def scroll(before, after):
    bottom_a, bottom_b = last_tinted_row(before), last_tinted_row(after)
    if bottom_a is None or bottom_b is None:
        return "error box not found in both screenshots"
    box = bottom_b - bottom_a
    hs_a = [p for p in (popups(windows_file(before)) or []) if p[0] == "handle"]
    hs_b = [p for p in (popups(windows_file(after)) or []) if p[0] == "handle"]
    if len(hs_a) != len(hs_b) or not hs_a:
        return f"box moved {box} px; handles {len(hs_a)} before and {len(hs_b)} after"
    moves = [(b[1] - a[1], b[2] - a[2]) for a, b in zip(hs_a, hs_b)]
    text = ", ".join(f"({dx},{dy})" for dx, dy in moves)
    verdict = "follow" if all(dx == 0 and abs(dy - box) <= 4 for dx, dy in moves) else "do not follow"
    return f"box moved {box} px; handles moved {text}; handles {verdict} the text"


def keyboard(img):
    # The keyboard's letter rows read as runs of single letters.
    from PIL import Image

    height = Image.open(img).size[1]
    for line in lines(img):
        if line["t"] > height / 2:
            if sum(1 for w in line["words"] if len(w["text"]) == 1) >= 5:
                return True
    return False


def ime_hide_button(img):
    # A small dark chevron in the left third of the navigation bar. The bar's
    # handle sits in the middle and is left out.
    from PIL import Image

    im = Image.open(img).convert("RGB")
    width, height = im.size
    px = im.load()
    points = [
        (x, y)
        for y in range(height - 140, height)
        for x in range(int(width * 0.35))
        if sum(px[x, y]) < 330
    ]
    if not 40 <= len(points) <= 600:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    if max(xs) - min(xs) > 60 or max(ys) - min(ys) > 40:
        return None
    return (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2


def main():
    command, img = sys.argv[1], sys.argv[2]
    if command == "keyboard":
        return 0 if keyboard(img) else 1
    if command == "lines":
        for line in lines(img):
            left = min(w["l"] for w in line["words"])
            right = max(w["r"] for w in line["words"])
            text = " ".join(w["text"] for w in line["words"])
            print(f"{line['t']} {line['b']} {left} {right} {text}")
        return 0
    if command in ("find", "box"):
        n = int(sys.argv[4]) if len(sys.argv) > 4 else 1
        found = pick(img, sys.argv[3], n)
        if found is None:
            return 1
        left, top, right, bottom = found
        if command == "find":
            print((left + right) // 2, (top + bottom) // 2)
        else:
            print(left, top, right, bottom)
        return 0
    if command == "diag":
        found = diag(img)
        if found is None:
            return 1
        print(found)
        return 0
    if command == "menu":
        print(menu(img, int(sys.argv[3]) if len(sys.argv) > 3 else None))
        return 0
    if command == "boxrows":
        top, bottom = light_red_rows(img)
        print(top, bottom)
        return 0 if bottom - top >= 20 else 1
    if command == "diaglast":
        found = diag_last(img)
        if found is None:
            return 1
        print(found)
        return 0
    if command == "below":
        found = below(img, sys.argv[3])
        if found is None:
            return 1
        print(found)
        return 0
    if command == "popups":
        print(describe_popups(img))
        return 0
    if command == "scroll":
        print(scroll(img, sys.argv[3]))
        return 0
    if command == "imehide":
        found = ime_hide_button(img)
        if found is None:
            return 1
        print(*found)
        return 0
    if command == "fieldtext":
        found = field_text(img, sys.argv[3], int(sys.argv[4]) if len(sys.argv) > 4 else 262)
        if found is None:
            return 1
        print(found)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
