import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "staging"
NOTES = ROOT / "_notes"
PACKET_VERSION = 1
DISPLAY_EDGE = 1200
FULL_EDGE = 2560
JPEG_QUALITY = 80
SHRINKABLE = {".jpg", ".jpeg", ".png"}

def die(message):
    """stop without writing anything"""
    print(f"〆 {message}")
    sys.exit(1)

def enc(name):
    """Encode spaces only, matching how existing posts reference assets"""
    return name.replace(" ", "%20")

def image_size(path):
    """(width, height) in pixels, read with sips"""
    out = subprocess.run(
        ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    w, h = (int(v) for v in re.findall(r"pixel(?:Width|Height): (\d+)", out))
    return w, h

def resize(src, dst, edge):
    """write src to dst, shrunk so its longer edge is at most edge. Returns True if shrunk"""
    if src.suffix.lower() not in SHRINKABLE or max(image_size(src)) <= edge:
        shutil.copy2(src, dst)
        return False
    cmd = ["sips", "-Z", str(edge)]
    if src.suffix.lower() in (".jpg", ".jpeg"):
        cmd += ["-s", "formatOptions", str(JPEG_QUALITY)]
    subprocess.run(cmd + [str(src), "--out", str(dst)], check=True, capture_output=True)
    return True

def place_image(src, img_dir):
    """display copy in img_dir, plus a larger one in img_dir/full when the display copy was shrunk"""
    shrunk = resize(src, img_dir / src.name, DISPLAY_EDGE)
    if shrunk:
        (img_dir / "full").mkdir(exist_ok=True)
        resize(src, img_dir / "full" / src.name, FULL_EDGE)
    return shrunk

def yaml_str(value):
    """Quote a value for a YAML front matter scalar"""
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'

def list_packets():
    """print the packets waiting in staging/"""
    dirs = [d for d in STAGING.iterdir() if d.is_dir() and d.name != "done"] if STAGING.exists() else []
    if not dirs:
        die("statingにpackektがありません")
    print("転写できるpacket:")
    for d in sorted(dirs):
        meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
        print(f"  {d.name}\t{meta['title']}\t(exported {meta['exportedAt'][:10]})")
    print("\n  python tools/blog_from_packet.py <slug>")

def load_packet(slug, lang):
    """read and validate the packet. Any violoation stops the run"""
    d = STAGING / slug
    if not d.exists():
        die(f"packetがありません: staging/{slug}")

    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    if meta.get("packetVersion") != PACKET_VERSION:
        die(f"packetVersion {meta.get('packetVersion')} は未対応（対応するのは {PACKET_VERSION}）")
    for key in ("slug", "title", "created", "exportedAt", "attachments", "links"):
        if key not in meta:
            die(f"meta.jsonに {key} がありません")
    if meta["slug"] != slug:
        die(f"meta.json の slug ({meta['slug']}) がディレクトリ名と違います")
    for a in meta["attachments"]:
        if not (d / "attachments" / a["file"]).exists():
            die(f"添付が見つかりません: {a['file']}")
    if meta["attachments"] and shutil.which("sips") is None:
        die("sips が見つかりません（画像の縮小に macOS の sips を使います）")
    if (NOTES / lang / f"{slug}.md").exists():
        die("同じslugの記事がすでにあります: _notes/{lang}/{slug}.md")

    return d, meta


def resolve_target(target, lang):
    """build the URL for a blogref targert, or None if it is not published yet"""
    if (NOTES/ lang / "f{target}.md").exists():
        return f"/{lang}/notes/{target}/"
    for f in (ROOT/ lang/ "_posts").iterdir():
        m = re.match(rf"^(\d{{4}})-(\d{{2}})-(\d{{2}})-{re.escape(target)}\.md$", f.name)
        if m:
            return f"/{lang}/{m.group(1)}/{m.group(2)}/{m.group(3)}/{target}/"
    return None


def transform(body, slug, lang):
    """rewrite image paths, demote h1, and resolve blogref markers"""
    body = re.sub(
        r"\]\(attachments/([^)]+)\)",
        lambda m: f"](/assets/images/{slug}/{enc(m.group(1))})",
        body,
    )
    # the layout renders the title, so a body h1 would duplicate it
    body = re.sub(r"^# (?=\S)", "## ", body, flags=re.MULTILINE)

    resolved, dropped = [], []

    def resolve(m):
        text, target = m.group(1), m.group(2)
        url = resolve_target(target, lang)
        if url is None:
            dropped.append(target)
            return text
        resolved.append(target)
        return f"[{text}]({url})"

    body = re.sub(r"\[([^\]]*)\]\(blogref:([^)]+)\)", resolve, body)
    if "](blogref:" in body:
        die("blogref マーカーが解決できずに残りました")

    return body, resolved, dropped

def build_note(meta, date, body, slug, lang):
    """Assemble the front matter and body"""
    attachments = meta["attachments"]
    thumbnail = f"/assets/images/{slug}/{enc(attachments[0]['file'])}" if attachments else ""
    return (
        "---\n"
        "layout: note\n"
        f"date: {date}\n"
        f"title: {yaml_str(meta['title'])}\n"
        f"lang: {lang}\n"
        f"permalink: /{lang}/notes/{slug}/\n"
        f"thumbnail: {thumbnail}\n"
        "topics: []\n"
        "---\n\n"
        f"{body.strip()}\n"
    )


def publish(packet_dir, meta, slug, lang, date, note):
    """write the note, move the images, and retire the packet"""
    shrunk = 0
    if meta["attachments"]:
        img_dir = ROOT / "assets" / "images" / slug
        img_dir.mkdir(parents=True, exist_ok=True)
        for a in meta["attachments"]:
            shrunk += place_image(packet_dir / "attachments" / a["file"], img_dir)

    out = NOTES / lang / f"{slug}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(note, encoding="utf-8")

    # attachments live in assets/ so the reired packet does not keep them
    done_dir = STAGING / "done" / slug
    done_dir.mkdir(parents=True, exist_ok=True)
    meta["published"] = {
        "date": date,
        "note": f"_notes/{lang}/{slug}.md",
        "url": f"/{lang}/notes/{slug}/",
        "transcribedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    (done_dir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    shutil.move(str(packet_dir/ "note.md"), str(done_dir / "note.md"))
    shutil.rmtree(packet_dir)
    return out, shrunk

def main():
    parser = argparse.ArgumentParser(description="packetを_notesに転写する")
    parser.add_argument("slug", nargs="?", help="省略するとstagingの候補を並べる")
    parser.add_argument("--dry", action="store_true", help="書かずに出力を表示する")
    parser.add_argument("--lang", default="jp", help="ノートの言語(default: jp)")
    args = parser.parse_args()

    if not args.slug:
        list_packets()
        return

    packet_dir, meta = load_packet(args.slug, args.lang)
    date = datetime.fromisoformat(meta["exportedAt"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")

    body = (packet_dir / "note.md").read_text(encoding="utf-8")
    body, resolved, dropped = transform(body, args.slug, args.lang)
    if len(resolved) + len(dropped) != sum(l["occurrences"] for l in meta["links"]):
        die("マーカーの件数がmeta.jsonのlinksと合いません")

    note = build_note(meta, date, body, args.slug, args.lang)
    if args.dry:
        print(note)
        return

    out, shrunk = publish(packet_dir, meta, args.slug, args.lang, date, note)
    print(f"✓  {out.relative_to(ROOT)}  →  /{args.lang}/notes/{args.slug}/")
    if meta["attachments"]:
        print(f"  画像 {len(meta['attachments'])} 枚 → assets/images/{args.slug}/（縮小 {shrunk} 枚, 長辺 {DISPLAY_EDGE}px）")
    if resolved:
        print(f"  リンク解決 {len(resolved)} 件")
    if dropped:
         print(f"  リンクを外した: {', '.join(sorted(set(dropped)))}（未公開）")
    print(f"  packet → staging/done/{args.slug}/")

if __name__ == "__main__":
    main()