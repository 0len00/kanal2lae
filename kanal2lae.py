#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kanal2lae - laeb Kanal 2 / Duoplay saate episoodi arvutisse.

Nouded: Python 3.8+ (midagi ei ole vaja pip-iga paigaldada).
Soovi korral ffmpeg: kui see on PATH-is, teisendatakse tulemus .mp4-ks,
muidu jaaetakse .ts fail (mangib VLC, MPC-HC, mpv).

Naitied:
    python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --koik
        -> laeb korraga alla KOIK saate osad (olemasolevad jaetakse vahele)
    python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid
        -> laeb alla eilse eetruse (EPG jargi)
    python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --list
        -> naitab koiki episoode
    python kanal2lae.py https://kanal2.ee/et/t/7503/reporter --date 2026-11-16
    python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --ep 46 --quality 720
    python kanal2lae.py "reporter" --last

Ilma argumentideta (voi LAE.bat-iga) kusib programm lingi ja seejarel, kas
laadida kõik osad korraga voi ainult eilne.
"""

import argparse
import datetime as dt
import html as htmllib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
import urllib.error
import urllib.parse
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

CHANNELS = ["k2", "d4ee", "d5ee", "d6ee", "d3ee", "duoone"]
EPG_URL = "https://tigu.kanal2.ee/epg/{channel}/json?date={date}"
SEARCH_URL = "https://kanal2.ee/et/search?show={query}"
DUOPLAY_URL = "https://duoplay.ee/{show_id}/{slug}"

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ----------------------------------------------------------------- abifunktsioonid

def say(text=""):
    print(text, flush=True)


def http_get(url, referer="https://duoplay.ee/", tries=4, timeout=45):
    """Tagastab (bytes, loplik_url). Proovib uuesti vorgutorke korral."""
    headers = {
        "User-Agent": UA,
        "Accept": "*/*",
        "Accept-Encoding": "identity",
        "Referer": referer,
    }
    last = None
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read(), resp.geturl()
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
            last = exc
            if attempt < tries:
                time.sleep(attempt * 2)
    raise RuntimeError(f"Ei saanud alla laadida {url}: {last}")


def safe_filename(name, maxlen=150):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    name = re.sub(r"\s+", " ", name).strip(" .")
    return name[:maxlen].rstrip(" .") or "saade"


# ----------------------------------------------------------------- saate tuvastamine

def show_from_url(text):
    """kanal2.ee / duoplay.ee lingist -> (show_id, slug)."""
    text = text.strip()
    m = re.search(r"(?:kanal2\.ee|duoplay\.ee)/(?:et/)?(?:t/|v/)?(\d+)(?:/([^/?#\s]+))?", text)
    if m:
        return int(m.group(1)), (m.group(2) or "")
    if re.fullmatch(r"\d+", text):
        return int(text), ""
    return None


def search_show(query):
    """Otsib kanal2.ee-st saate lingi. Tagastab [(id, slug, pealkiri)]."""
    html_text = http_get(SEARCH_URL.format(query=urllib.parse.quote(query)), referer="https://kanal2.ee/")[0]
    html_text = html_text.decode("utf-8", "replace")
    found = []
    for hit in re.finditer(r'href="(/et/t/(\d+)/([^"]+))"', html_text):
        path, sid, slug = hit.group(1), int(hit.group(2)), hit.group(3)
        if all(sid != f[0] for f in found):
            found.append((sid, slug, slug.replace("-", " ")))
    return found


def show_slug(show_id, slug):
    """Kui lingil puudub slug, otsi see kanal2.ee-st."""
    if slug:
        return slug
    html_text, _ = http_get(f"https://kanal2.ee/et/t/{show_id}", referer="https://kanal2.ee/")
    m = re.search(rf'href="/et/t/{show_id}/([^"]+)"', html_text.decode("utf-8", "replace"))
    if m:
        return m.group(1)
    raise RuntimeError(f"Saatele {show_id} ei leidnud kanal2.ee-st nime (slug). Anna link tervikuna.")


def duoplay_page(show_id, slug, episode_id=None):
    """Loeb Duoplay lehe <video-player> elemendist episoodi andmed (JSON)."""
    url = DUOPLAY_URL.format(show_id=show_id, slug=slug)
    if episode_id is not None:
        url += f"?ep={episode_id}"
    page = http_get(url)[0].decode("utf-8", "replace")
    marker = ':episode="'
    i = page.find(marker)
    if i < 0:
        if ':show="' in page:
            raise RuntimeError(f"Duoplay-l ei ole episoodi {episode_id} videot "
                               "(saade on lehel, aga see osa pole vaadatav).")
        raise RuntimeError("Duoplay lehelt ei leidnud videopleieri andmeid "
                           "(saade võib olla eetrist maas või leht muutunud).")
    start = i + len(marker)
    end = page.find('"', start)
    try:
        return json.loads(htmllib.unescape(page[start:end]))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Videopleieri andmete lugemine ebaõnnestus: {exc}")


def all_episodes(info):
    rows = []
    for season in info.get("seasons") or []:
        for ep in season.get("episodes") or []:
            rows.append({
                "id": ep.get("episode_id"),
                "season": season.get("number"),
                "nr": ep.get("episode_nr"),
                "title": ep.get("display_title") or ep.get("subtitle") or "",
                "subtitle": ep.get("subtitle") or "",
                "airtime": (ep.get("airtime") or "")[:10],
            })
    rows.sort(key=lambda r: r["airtime"])
    return rows


def find_episode(info, episode_id):
    for row in all_episodes(info):
        if row["id"] == episode_id:
            return row
    return None


# ----------------------------------------------------------------- EPG (eetrikava)

def epg_window(probe, channels=None):
    """Üks kava päring kanali kohta annab ~8 päeva (probe-1 ... probe+6)."""
    entries = []
    seen = set()
    for channel in channels or CHANNELS:
        try:
            raw, _ = http_get(EPG_URL.format(channel=channel, date=probe.isoformat()),
                              referer="https://tigu.kanal2.ee/")
            data = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            continue
        for entry in data:
            key = entry.get("import_id") or (entry.get("telecast_id"), entry.get("datetime_start"))
            if key in seen:
                continue
            seen.add(key)
            entry["_channel"] = channel
            entries.append(entry)
    entries.sort(key=lambda e: e.get("datetime_start") or "")
    return entries


def epg_day(day, channels=None):
    """Kogu valitud päeva saated kõigist Duo kanalitest."""
    wanted = day.isoformat()
    return [e for e in epg_window(day, channels)
            if (e.get("datetime_start") or "")[:10] == wanted]


def is_our_show(entry, show_id):
    """Kas kava kirje kuulub just sellele saatetähisele (id järgi, nime järgi ei tohi)."""
    if entry.get("telecast_id") == show_id:
        return True
    for field in ("url", "duoplay_url", "veebitv_url", "episode_cup"):
        value = entry.get(field) or ""
        m = re.search(r"(?:kanal2\.ee/et/t|duoplay\.ee)/(\d+)/", value)
        if m and int(m.group(1)) == show_id:
            return True
    return False


def find_airings(day, show_id, slug=None, channels=None):
    return [e for e in epg_day(day, channels) if is_our_show(e, show_id)]


def primary_airing(airings):
    """Päeva põhieetrus: eelista mitte-kordust, mitme korral hilisemat."""
    fresh = [a for a in airings if not a.get("repeat")]
    pool = fresh or airings
    return max(pool, key=lambda e: e.get("datetime_start") or "")


def airing_label(entry):
    tr = (entry.get("translations") or {}).get("et") or {}
    start = (entry.get("datetime_start") or "")[11:16]
    title = tr.get("title") or entry.get("original_title") or "?"
    sub = entry.get("subtitle") or ""
    return f"{entry.get('_channel')} {start}  {title}" + (f"  ({sub})" if sub else "")


def find_last_airing(show_id, slug=None, weeks=10, channels=None):
    """Viimane juba eetris olnud saade (nädal korraga tagasi)."""
    today = dt.date.today()
    now = dt.datetime.now().astimezone()
    for back in range(0, weeks):
        probe = today - dt.timedelta(days=7 * back)
        best = None
        for entry in epg_window(probe, channels):
            if not is_our_show(entry, show_id) or entry.get("unplanned"):
                continue
            start = entry.get("datetime_start") or ""
            try:
                started = dt.datetime.fromisoformat(start)
            except ValueError:
                continue
            if started > now:
                continue
            if best is None or start > best.get("datetime_start"):
                best = entry
        if best:
            return best
    return None


# ----------------------------------------------------------------- voog ja allalaadimine

def pick_variant(master_text, master_url, target_height):
    """Valib master-playlistist sobiva kvaliteedi (kuni target_height)."""
    lines = [l.strip() for l in master_text.splitlines() if l.strip()]
    variants = []
    for i, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        res = re.search(r"RESOLUTION=(\d+)x(\d+)", line)
        bw = re.search(r"BANDWIDTH=(\d+)", line)
        uri = ""
        for nxt in lines[i + 1:]:
            if not nxt.startswith("#"):
                uri = nxt
                break
        if not uri:
            continue
        height = int(res.group(2)) if res else 0
        variants.append({"height": height, "bandwidth": int(bw.group(1)) if bw else 0,
                         "url": urllib.parse.urljoin(master_url, uri)})
    if not variants:
        return None
    ok = [v for v in variants if target_height <= 0 or v["height"] <= target_height]
    pool = ok or variants
    return max(pool, key=lambda v: (v["height"], v["bandwidth"]))


def download_segment(url, path, tries=4):
    """Laeb ühe lõigu faili. Juba olemas olevat faili uuesti ei tõmba."""
    if os.path.exists(path) and os.path.getsize(path) > 0:
        return os.path.getsize(path)
    last = None
    for attempt in range(1, tries + 1):
        try:
            data, _ = http_get(url, referer="https://duoplay.ee/")
            if data:
                tmp = path + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(data)
                os.replace(tmp, path)
                return len(data)
        except Exception as exc:
            last = exc
            if attempt < tries:
                time.sleep(attempt)
    raise RuntimeError(f"Lõigu allalaadimine ebaõnnestus ({last}): {url}")


def download_stream(m3u8_url, out_path, quality=0, quiet=False, workers=8):
    """Laeb HLS voo segmenthaaval; jätkab katkenud allalaadimist."""
    master, final_url = http_get(m3u8_url)
    master_text = master.decode("utf-8", "replace")
    variant = pick_variant(master_text, final_url, quality)
    if variant:
        raw, vurl = http_get(variant["url"])
        playlist = raw.decode("utf-8", "replace")
    else:
        vurl, playlist = final_url, master_text

    if "#EXT-X-KEY" in playlist and "METHOD=NONE" not in playlist:
        raise RuntimeError("Voog on krüpteeritud (AES-128) - seda see programm ei ava.")

    segments = [urllib.parse.urljoin(vurl, l.strip())
                for l in playlist.splitlines()
                if l.strip() and not l.startswith("#")]
    if not segments:
        raise RuntimeError("Mängukirjast (playlist.m3u8) ei leidnud ühtegi videolõiku.")

    parts_dir = out_path + ".parts"
    os.makedirs(parts_dir, exist_ok=True)
    total = len(segments)
    if not quiet:
        dur = ""
        m = re.search(r"#EXT-X-ENDLIST", playlist)
        say(f"Kvaliteet: {variant['height']}p, lõike: {total}, korraga {workers}"
            f"{'' if m else ' (voog on veel pooleli)'}")
        say(f"Lõigud salvestatakse ajutiselt: {parts_dir}")

    started = time.time()
    state = {"done": 0, "bytes": 0}
    lock = threading.Lock()

    def fetch(idx):
        """Tõmbab ühe lõigu; kirjutab edenemise ühise loenduri kaudu."""
        path = os.path.join(parts_dir, f"seg_{idx:05d}.ts")
        size = download_segment(segments[idx - 1], path)
        with lock:
            state["done"] += 1
            state["bytes"] += size
            if not quiet:
                pct = state["done"] * 100.0 / total
                speed = state["bytes"] / max(time.time() - started, 0.001) / 1048576
                sys.stdout.write(f"\r  {state['done']}/{total}  {pct:5.1f}%  "
                                 f"{state['bytes']/1048576:7.1f} MB  {speed:5.1f} MB/s")
                sys.stdout.flush()

    # Lõigud tõmmatakse paralleelselt: ühe kaupa oodatakse iga ühenduse avamist,
    # mis teeb allalaadimise aeglaseks ka kiirel internetil.
    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        futures = [pool.submit(fetch, i) for i in range(1, total + 1)]
        try:
            for fut in as_completed(futures):
                fut.result()
        except BaseException:
            for fut in futures:
                fut.cancel()
            raise
    if not quiet:
        say()

    tmp_out = out_path + ".part"
    with open(tmp_out, "wb") as out:
        for idx in range(1, total + 1):
            part = os.path.join(parts_dir, f"seg_{idx:05d}.ts")
            with open(part, "rb") as fh:
                shutil.copyfileobj(fh, out, 1048576)
    shutil.rmtree(parts_dir, ignore_errors=True)
    os.replace(tmp_out, out_path)
    return out_path


_ffmpeg_hint_shown = False


def remux_to_mp4(ts_path):
    """Kui ffmpeg on olemas, tee .mp4 (ilma uuesti kodeerimata)."""
    global _ffmpeg_hint_shown
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        if not _ffmpeg_hint_shown:
            _ffmpeg_hint_shown = True
            say("\nffmpeg puudub - failid jäävad .ts kujule (mängib VLC / MPC-HC / mpv).")
            say("MP4 soovides paigalda ffmpeg, nt:  winget install Gyan.FFmpeg")
        return ts_path
    mp4_path = os.path.splitext(ts_path)[0] + ".mp4"
    say("\nTeisendan MP4-ks (ffmpeg)...")
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", ts_path,
           "-c", "copy", "-bsf:a", "aac_adtstoasc", mp4_path]
    result = subprocess.run(cmd)
    if result.returncode == 0 and os.path.exists(mp4_path):
        os.remove(ts_path)
        return mp4_path
    say("MP4 teisendus ebaõnnestus - jätan .ts faili alles.")
    return ts_path


# ----------------------------------------------------------------- peaprogramm

def fetch_episode_stream(show_id, slug, episode_id, wanted_row=None):
    info = duoplay_page(show_id, slug, episode_id)
    if info.get("episode_id") != episode_id:
        say(f"Hoiatus: episoodi {episode_id} ei avanenud, leht näitas episoodi {info.get('episode_id')}.")
    cup = info.get("cup") or {}
    url = cup.get("url")
    if not url:
        raise RuntimeError("Sellel episoodil ei ole enam voogedastuse linki (võib olla eetrist maas).")
    return info, url


def default_name(info, row):
    title = info.get("title") or "saade"
    season = info.get("season_id") or (row or {}).get("season")
    nr = info.get("episode_nr") or (row or {}).get("nr")
    subtitle = (info.get("subtitle") or (row or {}).get("title") or "").strip()
    bits = [title]
    season_s = str(season).strip() if season not in (None, "") else ""
    try:
        nr_i = int(nr)
    except (TypeError, ValueError):
        nr_i = None
    if season_s and nr_i is not None:
        if not season_s.isdigit():
            # hooaeg pole number (nt "2026-2") -> kasuta osa numbrit
            bits.append(f"{nr_i}. osa")
        elif int(season_s) >= 1900:          # hooaja numbri asemel on aasta (uudistesaated)
            bits.append(f"{nr_i}. osa")
        else:
            bits.append(f"{season_s}x{nr_i:02d}")
    name = " - ".join(bits)
    if subtitle:
        name += f" - {subtitle}"
    return safe_filename(name)


def download_episode(show_id, slug, episode_id, out_dir, quality=0, row=None, workers=8):
    """Laeb ühe episoodi. Tagastab (fail, kas_laaditi_uuesti)."""
    info, stream = fetch_episode_stream(show_id, slug, episode_id, row)
    out_path = os.path.join(out_dir, default_name(info, row) + ".ts")
    if os.path.exists(out_path):
        return out_path, False
    duration = (info.get("cup") or {}).get("duration") or 0
    say(f"\nLaen alla: {os.path.basename(out_path)}" +
        (f"  ({duration / 60:.0f} min)" if duration else ""))
    download_stream(stream, out_path, quality=quality, workers=workers)
    final = remux_to_mp4(out_path)
    say(f"Valmis: {os.path.basename(final)}  ({os.path.getsize(final) / 1048576:.0f} MB)")
    return final, True


def cmd_all(show_id, slug, out_dir, quality=0, workers=8):
    """Laeb korraga alla kõik saate episoodid (olemasolevad jätab vahele)."""
    info = duoplay_page(show_id, slug)
    rows = all_episodes(info)
    if not rows:
        say("Episoode ei leidnud.")
        return 1
    mbps = {1080: 5.0, 720: 3.0, 576: 2.0, 360: 0.8}
    rate = mbps.get(quality, 5.0)
    est_gb = len(rows) * 46 * 60 * rate / 8 / 1024
    label = "parim" if not quality else f"{quality}p"
    say(f"\n{info.get('title')}: {len(rows)} osa, kvaliteet {label}, kokku umbes {est_gb:.0f} GB")
    say(f"Salvestan: {out_dir}")
    say("Juba olemas olevad osad jäetakse vahele - pooleli jäänud töö jätkub sealt, kus katkes.")
    if sys.stdin is not None and sys.stdin.isatty():
        answer = input("Kas alustan? (J/e): ").strip().lower()
        if answer.startswith("e"):
            say("Katkestatud.")
            return 0

    done = skipped = failed = 0
    for i, row in enumerate(rows, 1):
        say(f"\n=== [{i}/{len(rows)}] {row['title']} ({row['airtime']}) ===")
        try:
            _, new = download_episode(show_id, slug, row["id"], out_dir, quality, row, workers)
            if new:
                done += 1
            else:
                skipped += 1
                say("  juba olemas, jätan vahele")
        except Exception as exc:
            failed += 1
            say(f"  Viga: {exc}")
    say(f"\nKokku: {done} uut faili, {skipped} juba olemas, {failed} ebaõnnestus.")
    say(f"Kaust: {out_dir}")
    return 0 if failed == 0 else 1


def cmd_list(show_id, slug):
    info = duoplay_page(show_id, slug)
    rows = all_episodes(info)
    say(f"\n{info.get('title')}  (kanal2.ee id {show_id}, episoode: {len(rows)})\n")
    say(f"{'ep-id':>6}  {'hooaeg':>6}  {'osa':>3}  {'eeter':10}  pealkiri")
    say("-" * 78)
    for row in rows:
        say(f"{row['id']:>6}  {str(row['season']):>6}  {str(row['nr']):>3}  "
            f"{row['airtime']:10}  {row['title']}")
    say("\nAllalaadimine:  --ep <ep-id>   (nt --ep %s)" % (rows[-1]["id"] if rows else "12"))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Laeb Kanal 2 / Duoplay saate episoodi arvutisse (vaikimisi eilse eetruse).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Näited:\n"
               "  python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --koik\n"
               "  python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid\n"
               "  python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --list\n"
               "  python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --ep 46\n"
               "  python kanal2lae.py https://kanal2.ee/et/t/7503/reporter --date 2026-11-16\n")
    parser.add_argument("show", nargs="?", help="kanal2.ee saate link (või saate nimi)")
    parser.add_argument("--date", help="kuupäev kujul AAAA-KK-PP (vaikimisi eile)")
    parser.add_argument("--ep", type=int, help="konkreetse episoodi id (vt --list)")
    parser.add_argument("--list", action="store_true", help="näita kõiki episoode ja lõpeta")
    parser.add_argument("--last", action="store_true", help="viimane juba eetris olnud osa")
    parser.add_argument("--koik", "--all", dest="koik", action="store_true",
                        help="laadi korraga alla KÕIK saate episoodid")
    parser.add_argument("--quality", default="max",
                        help="kuni 1080 / 720 / 576 / 360 (vaikimisi parim)")
    parser.add_argument("--out", default=".", help="kaust, kuhu fail salvestada (vaikimisi praegune)")
    parser.add_argument("--threads", type=int, default=8,
                        help="mittu videolõiku korraga alla laadida (vaikimisi 8)")
    parser.add_argument("--channel", action="append",
                        help="otsi kava ainult sellest kanalist (nt k2); võib korrata")
    args = parser.parse_args(argv)

    target_quality = 0
    if args.quality and args.quality.lower() not in ("max", "best", "parim"):
        m = re.search(r"\d+", args.quality)
        target_quality = int(m.group(0)) if m else 0

    show_arg = args.show
    if not show_arg:
        say("Kleebi saate link kanal2.ee-lt (nt https://kanal2.ee/et/t/17/uhikarotid):")
        show_arg = input("> ").strip()
        if not show_arg:
            say("Link puudub.")
            return 2

    parsed = show_from_url(show_arg)
    if parsed is None:
        hits = search_show(show_arg)
        if not hits:
            say(f'Ei leidnud kanal2.ee-st saadet "{show_arg}".')
            return 2
        if len(hits) > 1:
            say("Leidsin mitu vastet, vali number:")
            for i, (sid, slug, title) in enumerate(hits, 1):
                say(f"  {i}) {title}  (id {sid})")
            choice = input("> ").strip()
            if not choice.isdigit() or not 1 <= int(choice) <= len(hits):
                say("Tühistatud.")
                return 2
            parsed = hits[int(choice) - 1][:2]
        else:
            parsed = hits[0][:2]

    show_id, slug = parsed
    slug = show_slug(show_id, slug)
    say(f"Saade: {show_id}/{slug}")

    if args.list:
        cmd_list(show_id, slug)
        return 0

    if not args.show and not (args.ep or args.date or args.last) and sys.stdin.isatty():
        answer = input("\nKas laadida alla KÕIK osad? (j = kõik, e = ainult eile) [e]: ")
        if answer.strip().lower().startswith("j"):
            args.koik = True

    out_dir = os.path.abspath(args.out)
    os.makedirs(out_dir, exist_ok=True)

    workers = max(1, args.threads)

    # 1) kõik osad korraga
    if args.koik:
        return cmd_all(show_id, slug, out_dir, target_quality, workers)

    # 2) konkreetne episood
    if args.ep:
        row = find_episode(duoplay_page(show_id, slug), args.ep)
        say(f"Episood: {row['title'] if row else args.ep} ({row['airtime'] if row else ''})")
        final, new = download_episode(show_id, slug, args.ep, out_dir, target_quality, row, workers)
        if not new:
            say(f"\nFail on juba olemas: {final}")
        return 0
    else:
        # 2) eetruse järgi: --last, --date või vaikimisi eile
        channels = args.channel
        if args.last:
            entry = find_last_airing(show_id, slug, channels=channels)
            if not entry:
                say("Ei leidnud selle saate eetruseid viimase 10 nädala kavast.")
                return 1
            broadcast = (entry.get("datetime_start") or "")[:10]
            say(f"Viimane eetrus: {airing_label(entry)}  ({broadcast})")
        else:
            day = dt.date.today() - dt.timedelta(days=1)
            if args.date:
                try:
                    day = dt.date.fromisoformat(args.date)
                except ValueError:
                    say("Kuupäev peab olema kujul AAAA-KK-PP.")
                    return 2
            say(f"Otsin kavast: {day.isoformat()} ...")
            airings = find_airings(day, show_id, slug, channels)
            if not airings:
                say(f"\n{day.isoformat()} ei olnud seda saadet üheski Duo kanalis eetris.")
                say("Valikud:")
                say("  --last        viimane juba eetris olnud osa")
                say("  --date AAAA-KK-PP   muu kuupäev")
                say("  --list        kõik episoodid (siis --ep <ep-id>)")
                return 1
            entry = primary_airing(airings)
            broadcast = day.isoformat()
            if len(airings) > 1:
                say("Sama päeva eetrused (valin mitte-korduse):")
                for item in airings:
                    say("  " + airing_label(item))
            say(f"Eetris: {airing_label(entry)}")

        episode_id = entry.get("episode_id")
        if not episode_id:
            say("Kavas ei ole selle saate episoodi ID-d - kasuta --ep <ep-id> (vt --list).")
            return 1
        row = find_episode(duoplay_page(show_id, slug), episode_id)

    final, new = download_episode(show_id, slug, episode_id, out_dir, target_quality, row, workers)
    if not new:
        say(f"\nFail on juba olemas: {final}")
        say("Kui tahad uuesti, kustuta see fail.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("\nKatkestatud. Osa jääb .parts kausta, järgmine käivitus jätkab sealt.")
        sys.exit(130)
    except Exception as exc:
        say(f"\nViga: {exc}")
        sys.exit(1)
