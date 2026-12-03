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
REQUIRED_KEYS = ("slug", "title", "created", "exportedAt", "attachments", "links")
MARKER = re.compile(r"\[([^\]]*)\]\(blogref:([^)]+)\)")
DISPLAY_EDGE = 1200
FULL_EDGE = 2560
JPEG_QUALITY = 80
SHRINKABLE = {".jpg", ".jpeg", ".png"}

def die(message):
    """stop without writing anything"""
    print(f"〆 {message}")
    sys.exit(1)

def die_if(condition, message):
    """stop without writing anything when condition holds"""
    if condition:
        die(message)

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

def sips_resize_cmd(src, dst, edge):
    """the sips command that writes src to dst with its longer edge at edge"""
    quality = ["-s", "formatOptions", str(JPEG_QUALITY)] if src.suffix.lower() in (".jpg", ".jpeg") else []
    return ["sips", "-Z", str(edge), *quality, str(src), "--out", str(dst)]

def resize(src, dst, edge):
    """write src to dst, shrunk so its longer edge is at most edge. Returns True if shrunk"""
    if src.suffix.lower() not in SHRINKABLE or max(image_size(src)) <= edge:
        shutil.copy2(src, dst)
        return False
    subprocess.run(sips_resize_cmd(src, dst, edge), check=True, capture_output=True)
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

def waiting_packets():
    """packet dirs in staging/, excluding done/"""
    if not STAGING.exists():
        return []
    return sorted(d for d in STAGING.iterdir() if d.is_dir() and d.name != "done")

def packet_line(d):
    """one line of the packet listing"""
    meta = json.loads((d / "meta.json").read_text(encoding="utf-8"))
    return f"  {d.name}\t{meta['title']}\t(exported {meta['exportedAt'][:10]})"

def list_packets():
    """print the packets waiting in staging/"""
    dirs = waiting_packets()
    die_if(not dirs, "statingにpackektがありません")
    print("\n".join(["転写できるpacket:", *map(packet_line, dirs), "\n  python tools/blog_from_packet.py <slug>"]))

def read_meta(d):
    """meta.json of the packet dir d"""
    die_if(not d.exists(), f"packetがありません: staging/{d.name}")
    return json.loads((d / "meta.json").read_text(encoding="utf-8"))

def check_meta(meta, slug):
    """stop if meta.json breaks the packet contract"""
    die_if(meta.get("packetVersion") != PACKET_VERSION,
           f"packetVersion {meta.get('packetVersion')} は未対応（対応するのは {PACKET_VERSION}）")
    missing = next((key for key in REQUIRED_KEYS if key not in meta), None)
    die_if(missing is not None, f"meta.jsonに {missing} がありません")
    die_if(meta["slug"] != slug, f"meta.json の slug ({meta['slug']}) がディレクトリ名と違います")

def check_files(d, meta, lang):
    """stop if an attachment is missing, sips is unavailable, or the note already exists"""
    missing = next((a["file"] for a in meta["attachments"] if not (d / "attachments" / a["file"]).exists()), None)
    die_if(missing is not None, f"添付が見つかりません: {missing}")
    die_if(meta["attachments"] and shutil.which("sips") is None,
           "sips が見つかりません（画像の縮小に macOS の sips を使います）")
    die_if((NOTES / lang / f"{meta['slug']}.md").exists(), "同じslugの記事がすでにあります: _notes/{lang}/{slug}.md")

def load_packet(slug, lang):
    """read and validate the packet. Any violoation stops the run"""
    d = STAGING / slug
    meta = read_meta(d)
    check_meta(meta, slug)
    check_files(d, meta, lang)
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

def marker_link(m, urls):
    """the markdown link for a blogref marker, or its plain text when the target is unpublished"""
    url = urls[m.group(2)]
    return f"[{m.group(1)}]({url})" if url else m.group(1)

def resolve_markers(body, lang):
    """replace blogref markers. Returns the body and the targets resolved and dropped, per occurrence"""
    targets = [target for _, target in MARKER.findall(body)]
    urls = {target: resolve_target(target, lang) for target in set(targets)}
    body = MARKER.sub(lambda m: marker_link(m, urls), body)
    die_if("](blogref:" in body, "blogref マーカーが解決できずに残りました")
    return body, *split_targets(targets, urls)

def split_targets(targets, urls):
    """(resolved, dropped) targets, per occurrence"""
    return [t for t in targets if urls[t]], [t for t in targets if not urls[t]]

def rewrite_images(body, slug):
    """point attachment references at assets/images/<slug>/"""
    return re.sub(
        r"\]\(attachments/([^)]+)\)",
        lambda m: f"](/assets/images/{slug}/{enc(m.group(1))})",
        body,
    )

def transform(body, slug, lang):
    """rewrite image paths, demote h1, and resolve blogref markers"""
    body = rewrite_images(body, slug)
    # the layout renders the title, so a body h1 would duplicate it
    body = re.sub(r"^# (?=\S)", "## ", body, flags=re.MULTILINE)
    return resolve_markers(body, lang)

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

def export_date(meta):
    """the note's date: the day the packet was exported, in local time"""
    return datetime.fromisoformat(meta["exportedAt"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")

def render(packet_dir, meta, lang):
    """the note text, and the (resolved, dropped) link targets"""
    body = (packet_dir / "note.md").read_text(encoding="utf-8")
    body, resolved, dropped = transform(body, meta["slug"], lang)
    die_if(len(resolved) + len(dropped) != sum(l["occurrences"] for l in meta["links"]),
           "マーカーの件数がmeta.jsonのlinksと合いません")
    return build_note(meta, export_date(meta), body, meta["slug"], lang), (resolved, dropped)


def place_images(packet_dir, meta):
    """copy the attachments into assets/images/<slug>/. Returns how many were shrunk"""
    if not meta["attachments"]:
        return 0
    img_dir = ROOT / "assets" / "images" / meta["slug"]
    img_dir.mkdir(parents=True, exist_ok=True)
    return sum(place_image(packet_dir / "attachments" / a["file"], img_dir) for a in meta["attachments"])

def write_note(slug, lang, note):
    """write the note into _notes/<lang>/"""
    out = NOTES / lang / f"{slug}.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(note, encoding="utf-8")
    return out

def published_record(slug, lang, date):
    """what the retired meta.json records about the transcription"""
    return {
        "date": date,
        "note": f"_notes/{lang}/{slug}.md",
        "url": f"/{lang}/notes/{slug}/",
        "transcribedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
    }

def record_published(meta, lang):
    """write meta.json with its published record into staging/done/<slug>/. Returns that dir"""
    done_dir = STAGING / "done" / meta["slug"]
    done_dir.mkdir(parents=True, exist_ok=True)
    published = {**meta, "published": published_record(meta["slug"], lang, export_date(meta))}
    (done_dir / "meta.json").write_text(json.dumps(published, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return done_dir

def retire_packet(packet_dir, meta, lang):
    """move note.md and the recorded meta.json to staging/done/, and remove the packet"""
    # attachments live in assets/ so the reired packet does not keep them
    done_dir = record_published(meta, lang)
    shutil.move(str(packet_dir/ "note.md"), str(done_dir / "note.md"))
    shutil.rmtree(packet_dir)

def publish(packet_dir, meta, lang, note):
    """write the note, move the images, and retire the packet"""
    shrunk = place_images(packet_dir, meta)
    out = write_note(meta["slug"], lang, note)
    retire_packet(packet_dir, meta, lang)
    return out, shrunk


def report(args, meta, out, shrunk, links):
    """print what the transcription did"""
    resolved, dropped = links
    lines = [
        f"✓  {out.relative_to(ROOT)}  →  /{args.lang}/notes/{args.slug}/",
        f"  画像 {len(meta['attachments'])} 枚 → assets/images/{args.slug}/（縮小 {shrunk} 枚, 長辺 {DISPLAY_EDGE}px）"
        if meta["attachments"] else None,
        f"  リンク解決 {len(resolved)} 件" if resolved else None,
        f"  リンクを外した: {', '.join(sorted(set(dropped)))}（未公開）" if dropped else None,
        f"  packet → staging/done/{args.slug}/",
    ]
    print("\n".join(line for line in lines if line))

def parse_args():
    parser = argparse.ArgumentParser(description="packetを_notesに転写する")
    parser.add_argument("slug", nargs="?", help="省略するとstagingの候補を並べる")
    parser.add_argument("--dry", action="store_true", help="書かずに出力を表示する")
    parser.add_argument("--lang", default="jp", help="ノートの言語(default: jp)")
    return parser.parse_args()

def prepare(args):
    """load and validate the packet and render its note, writing nothing"""
    packet_dir, meta = load_packet(args.slug, args.lang)
    note, links = render(packet_dir, meta, args.lang)
    return packet_dir, meta, note, links

def preview(args):
    """--dry: print the note instead of writing it"""
    _, _, note, _ = prepare(args)
    print(note)

def transcribe(args):
    """write the note and images, retire the packet, and report"""
    packet_dir, meta, note, links = prepare(args)
    out, shrunk = publish(packet_dir, meta, args.lang, note)
    report(args, meta, out, shrunk, links)

def main():
    args = parse_args()
    if not args.slug:
        list_packets()
        return
    (preview if args.dry else transcribe)(args)

if __name__ == "__main__":
    main()
