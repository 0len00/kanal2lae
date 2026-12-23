# kanal2lae

Tõmbab Kanal 2 / Duoplay saadete videod arvutisse (HLS voog otse duoplay.ee lehelt).

## Kiiresti: topeltklõps

1. Ava kaust, kus programm asub (nt `C:\Users\<sinu nimi>\Documents\kanal2-lae`).
2. Tee topeltklõps failil **`LAE.bat`**.
3. Kleebi küsides saate link kanal2.ee-lt, nt
   `https://kanal2.ee/et/t/17/uhikarotid`
4. Küsimusele `Kas laadida alla KÕIK osad?` vasta:
   - `j` — kõik osad korraga
   - `e` (või lihtsalt Enter) — ainult eilne eetrus

Failid tekivad samasse kausta, kus programm töötab.

## Käsurealt

```
cd C:\Users\<sinu nimi>\Documents\kanal2-lae
python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --koik --quality 720
```

Kõik käsklused:

| Käsklus | Mida teeb |
|---|---|
| `python kanal2lae.py <link> --koik` | laeb **kõik** saate osad (valmis osad jätab vahele) |
| `python kanal2lae.py <link>` | laeb **eilse eetruse** (vaatab TV-kavast, mis eile eetris oli) |
| `python kanal2lae.py <link> --list` | näitab kõiki osi ja nende ID-sid |
| `python kanal2lae.py <link> --ep 46` | laeb kindla osa (`--list` näitab ID-d) |
| `python kanal2lae.py <link> --date 2026-11-17` | laeb selle kuupäeva eetruse |
| `python kanal2lae.py <link> --last` | laeb viimase juba eetris olnud osa |
| `python kanal2lae.py <link> --quality 720` | kvaliteet: 1080 / 720 / 576 / 360 (vaikimisi parim) |
| `python kanal2lae.py <link> --out D:\Saaded` | salvestab teise kausta |
| `python kanal2lae.py <link> --threads 16` | mitu lõiku korraga (vaikimisi 8; 16 on mõistlik lagi) |

Link võib olla ka saate nimi, nt `python kanal2lae.py "reporter" --last`.
Kui link puudub, küsib programm selle ise.

## Suurus

Üks ~46-minutiline osa: ~1,7 GB (1080p), ~1,0 GB (720p), ~280 MB (360p).
Ühikarotid (46 osa) kokku: ~74 GB / ~45 GB / ~13 GB.

## Kuidas see töötab

- Loeb kanal2.ee / duoplay.ee lehelt videopleieri andmed ja episoodi ID.
- Duoplay voog on tavaline HLS (`playlist.m3u8`), mis on lehel avalik —
  sisselogimist ega tellimust ei ole vaja. Programmi puhul ei ole tegu
  DRM-i ega kaitse läbimurdmisega; kui voog on krüpteeritud, programm
  ütleb seda ja katkeb.
- Lõigud tõmmatakse paralleelselt (vaikimisi 8 korraga), sest ükshaaval
  ootab programm iga lõigu puhul uue ühenduse avamist (~1 s lõigu kohta).

## Katkestamine ja jätkamine

Kui allalaadimine katkeb (Ctrl+C, voolukatkestus, internet), käivita
**sama käsk uuesti**. Valmis osad jäetakse vahele ja pooleli olev osa
jätkub sealt, kus ta oli — lõigud hoitakse ajutiselt `<fail>.parts`
kaustas, mis kustub automaatselt, kui osa on valmis.

## Failide vaatamine

Failid tulevad `.ts` kujul (MPEG-TS). Neid mängivad **VLC**, MPC-HC ja mpv.
Windowsi oma pleieriga ei pruugi avaneda.

Soovid `.mp4`-i? Paigalda ffmpeg:

```
winget install Gyan.FFmpeg
```

Kui ffmpeg on arvutis olemas, teeb programm iga faili lõpus automaatselt
`.mp4` (ilma uuesti kodeerimata) ja kustutab `.ts` faili.

## Kui midagi ei tööta

| Probleem | Lahendus |
|---|---|
| "ei olnud seda saadet üheski Duo kanalis eetris" | saade ei olnud sellel päeval eetris — vaata `--list` või kasuta `--date` |
| "Duoplay-l ei ole episoodi ... videot" | see osa pole vaadatav (eetrist maas või ei kuulu voogedastusse) |
| "Voog on krüpteeritud (AES-128)" | seda voogu see programm ei ava |
| Programmi viga / leht on muutunud | kanal2.ee võib oma lehte uuendada, siis tuleb programmi parandada |
| Keskkond välismaal | osa sisust on Eesti IP-aadressile piiratud |

## Nõuded

- Python 3.8+ (`python --version`). Midagi ei ole vaja pip-iga paigaldada.
- Soovi korral ffmpeg (vt ülal).

## Teisele arvutile (GitHub)

Kood on aadressil https://github.com/0len00/kanal2lae

```
git clone https://github.com/0len00/kanal2lae.git
cd kanal2lae
python kanal2lae.py https://kanal2.ee/et/t/17/uhikarotid --koik
```

Allalaaditud videod (.ts, .mp4) ja ajutised failid on `.gitignore`-s,
seega need GitHubi ei lähe.

## Märkus

Kasuta isiklikuks vaatamiseks. Saadete edasi levitamine ei ole lubatud.
