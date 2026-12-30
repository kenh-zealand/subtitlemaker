#!/usr/bin/env python3
"""Undertekst som GNOME-app.

Vinduet styrer motoren (undertekst.py), som kører i sit eget Python-miljø: én proces pr. video.
Motoren sender sin fremgang som JSON-linjer, der begynder med @@.
"""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

try:
    gi.require_version("Secret", "1")
    from gi.repository import Secret  # noqa: E402
except (ValueError, ImportError):
    Secret = None

APP_ID = "dk.keha.Undertekst"
HER = Path(__file__).resolve().parent
MOTOR = HER / "undertekst.py"
VENV_PY = HER / ".venv" / "bin" / "python"
KONFIG = Path(GLib.get_user_config_dir()) / "undertekst"
INDSTILLINGER = KONFIG / "indstillinger.json"
ORDLISTE = KONFIG / "ordliste.txt"

VIDEO = {".mp4", ".mkv", ".avi", ".mov", ".m4v", ".mpg", ".mpeg", ".wmv", ".webm",
         ".ts", ".m2ts", ".vob", ".flv", ".ogv", ".3gp", ".divx",
         ".mp3", ".m4a", ".wav", ".flac", ".ogg", ".opus", ".aac", ".wma"}

SPROG = [("da", "Dansk"), ("en", "Engelsk"), ("sv", "Svensk"), ("no", "Norsk"), ("de", "Tysk"),
         ("fr", "Fransk"), ("es", "Spansk"), ("it", "Italiensk"), ("nl", "Hollandsk"),
         ("pl", "Polsk"), ("pt", "Portugisisk"), ("fi", "Finsk"), ("is", "Islandsk")]
TALE = [("", "Genkend automatisk")] + SPROG
KVALITET = [("grundig", "Grundig – to talemodeller krydstjekkes"), ("hurtig", "Hurtig – kun den lille model")]
AI = [("claude", "Claude (dit Claude-abonnement)"),
      ("chatgpt", "ChatGPT (dit ChatGPT-abonnement)"),
      ("anthropic-api", "Claude med API-nøgle"),
      ("openai-api", "ChatGPT med API-nøgle"),
      ("ingen", "Ingen – kun råtekst, helt lokalt")]
AI_KORT = {"claude": "Claude", "chatgpt": "ChatGPT", "anthropic-api": "Claude (API)",
           "openai-api": "ChatGPT (API)", "ingen": "ingen AI"}
MODEL_HJAELP = {"claude": "f.eks. sonnet eller opus (tom = sonnet)",
                "chatgpt": "tom = ChatGPT's standardmodel",
                "anthropic-api": "tom = claude-opus-5-6",
                "openai-api": "tom = gpt-5"}

STANDARD = {"ai": "claude", "modeller": {}, "tale": "", "sprog": "da", "kvalitet": "grundig",
            "overskriv": False, "undermapper": True, "overvaagede": [], "overvaag": False,
            "interval": 10, "opsat": False}

FORKLARING = """<b>Sådan laver Undertekst undertekster</b>

1. <b>Finder talen</b> i lyden og springer musik og pauser over.
2. <b>Lytter to gange</b> med to forskellige talemodeller (Whisper), lokalt på din maskine. \
Med kvaliteten <i>hurtig</i> lytter den kun én gang.
3. <b>Retter fejl</b> i navne, ordspil og misforståede ord: AI-tjenesten sammenligner de to versioner \
og bruger din ordliste.
4. <b>Oversætter</b> til det valgte sprog med en fast ordliste for hele filmen.
5. <b>Gemmer</b> undertekster ved siden af videoen, f.eks. <tt>Film.en.srt</tt> og <tt>Film.da.srt</tt>.

<b>Lyden forlader aldrig din maskine.</b> Kun den genkendte tekst, filnavnet og mappens navn sendes \
til den AI-tjeneste, du vælger. Vælger du <i>Ingen</i>, sendes intet, og du får kun råtekst på det \
sprog, der tales.

Afbryder du, er det færdige gemt, og næste kørsel fortsætter, hvor den slap. \
Videoer, der allerede har undertekster på det valgte sprog, springes over.

Resultatet er maskinlavet. Tjek navne, tal og citater, hvis teksten skal bruges til mere end \
at se filmen. Brug kun værktøjet til materiale, du har ret til at bearbejde."""


# ---------------------------------------------------------------- hjælpere

def laes_indstillinger() -> dict:
    d = dict(STANDARD)
    try:
        d.update(json.loads(INDSTILLINGER.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return d


def gem_indstillinger(d: dict) -> None:
    KONFIG.mkdir(parents=True, exist_ok=True)
    tmp = INDSTILLINGER.with_suffix(".part")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, INDSTILLINGER)


def find_program(navn: str) -> str | None:
    fundet = shutil.which(navn)
    if fundet:
        return fundet
    for p in (Path.home() / f".local/bin/{navn}", Path.home() / f".{navn}/local/{navn}",
              Path.home() / f".npm-global/bin/{navn}",
              *sorted(Path.home().glob(f".nvm/versions/node/*/bin/{navn}"), reverse=True)):
        if p.is_file():
            return str(p)
    return None


def miljoe() -> dict:
    """Søgesti, der også finder claude, codex og node, når appen startes fra et ikon."""
    env = dict(os.environ)
    ekstra = [str(Path.home() / ".local/bin"), str(Path.home() / ".npm-global/bin")]
    ekstra += [str(p) for p in sorted(Path.home().glob(".nvm/versions/node/*/bin"), reverse=True)]
    env["PATH"] = os.pathsep.join(ekstra + [env.get("PATH", "/usr/bin:/bin")])
    return env


def koer_kort(kommando: list[str], timeout: float = 30) -> tuple[int, str]:
    try:
        k = subprocess.run(kommando, capture_output=True, text=True, timeout=timeout, env=miljoe(),
                           stdin=subprocess.DEVNULL)
        return k.returncode, (k.stdout + k.stderr).strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def i_baggrunden(arbejde, faerdig) -> None:
    """Kører arbejde() i en tråd og faerdig(resultat) i vinduets tråd bagefter."""
    def traad():
        try:
            r = arbejde()
        except Exception as e:  # noqa: BLE001 - vises for brugeren
            r = e
        GLib.idle_add(faerdig, r)
    threading.Thread(target=traad, daemon=True).start()


def aabn_terminal(titel: str, kommando: str) -> None:
    """Åbner et terminalvindue til ting, brugeren selv skal svare på (login, adgangskode)."""
    script = f'{kommando}; echo; read -rp "Færdig. Tryk Enter for at lukke vinduet."'
    for t in (["gnome-terminal", f"--title={titel}", "--", "bash", "-lc", script],
              ["kgx", f"--title={titel}", "-e", "bash", "-lc", script],
              ["x-terminal-emulator", "-e", "bash", "-lc", script]):
        if shutil.which(t[0]):
            subprocess.Popen(t, env=miljoe(), start_new_session=True)
            return
    raise OSError("Der blev ikke fundet et terminalprogram.")


SKEMA = None


def noegle_skema():
    global SKEMA
    if SKEMA is None and Secret is not None:
        SKEMA = Secret.Schema.new(APP_ID, Secret.SchemaFlags.NONE,
                                  {"tjeneste": Secret.SchemaAttributeType.STRING})
    return SKEMA


def hent_noegle(tjeneste: str) -> str | None:
    if noegle_skema() is None:
        return None
    try:
        return Secret.password_lookup_sync(noegle_skema(), {"tjeneste": tjeneste}, None)
    except GLib.Error:
        return None


def gem_noegle(tjeneste: str, vaerdi: str) -> None:
    if noegle_skema() is None:
        raise OSError("GNOME's nøglering er ikke tilgængelig.")
    if vaerdi:
        Secret.password_store_sync(noegle_skema(), {"tjeneste": tjeneste}, Secret.COLLECTION_DEFAULT,
                                   f"Undertekst: API-nøgle til {tjeneste}", vaerdi, None)
    else:
        Secret.password_clear_sync(noegle_skema(), {"tjeneste": tjeneste}, None)


def undertekst_findes(fil: Path, sprog: str) -> Path | None:
    for mappe in (fil.parent, HER / "Undertekster" / fil.parent.name):
        f = mappe / f"{fil.stem}.{sprog}.srt"
        if f.exists():
            return f
    return None


def find_videoer(sti: Path, undermapper: bool) -> list[Path]:
    if sti.is_file():
        return [sti] if sti.suffix.lower() in VIDEO else []
    if not sti.is_dir():
        return []
    import re
    kandidater = sti.rglob("*") if undermapper else sti.iterdir()
    ud = [f for f in kandidater if f.suffix.lower() in VIDEO and not f.name.startswith(".")
          and f.is_file()]
    return sorted(ud, key=lambda f: [int(d) if d.isdigit() else d.lower()
                                     for d in re.split(r"(\d+)", str(f))])


def combo(titel: str, valg: list[tuple[str, str]], vaerdi: str, undertitel: str = "") -> Adw.ComboRow:
    r = Adw.ComboRow(title=titel, subtitle=undertitel)
    r.set_model(Gtk.StringList.new([v[1] for v in valg]))
    koder = [v[0] for v in valg]
    r.set_selected(koder.index(vaerdi) if vaerdi in koder else 0)
    r.koder = koder
    return r


# ---------------------------------------------------------------- én video i køen

class Opgave:
    VENTER, KOERER, FAERDIG, DELVIS, FEJL, SPRUNGET = range(6)

    def __init__(self, fil: Path):
        self.fil = fil
        self.status = Opgave.VENTER
        self.tekst = "Venter"
        self.andel = 0.0
        self.gemt: list[str] = []
        self.raekke = Adw.ActionRow(title=GLib.markup_escape_text(fil.name),
                                    subtitle=GLib.markup_escape_text(str(fil.parent)))
        self.raekke.set_subtitle_lines(2)
        self.ikon = Gtk.Image.new_from_icon_name("content-loading-symbolic")
        self.raekke.add_prefix(self.ikon)
        self.bar = Gtk.ProgressBar(valign=Gtk.Align.CENTER, width_request=120, visible=False)
        self.raekke.add_suffix(self.bar)
        self.knapper = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
        self.raekke.add_suffix(self.knapper)

    def vis(self):
        ikoner = {Opgave.VENTER: ("content-loading-symbolic", "dim-label"),
                  Opgave.KOERER: ("media-playback-start-symbolic", "accent"),
                  Opgave.FAERDIG: ("object-select-symbolic", "success"),
                  Opgave.DELVIS: ("dialog-warning-symbolic", "warning"),
                  Opgave.FEJL: ("dialog-error-symbolic", "error"),
                  Opgave.SPRUNGET: ("object-select-symbolic", "success")}
        navn, klasse = ikoner[self.status]
        self.ikon.set_from_icon_name(navn)
        self.ikon.set_css_classes([klasse])
        self.raekke.set_subtitle(GLib.markup_escape_text(self.tekst))
        self.bar.set_visible(self.status == Opgave.KOERER)
        self.bar.set_fraction(self.andel)


# ---------------------------------------------------------------- opsætning

class Opsaetning(Adw.PreferencesDialog):
    def __init__(self, app_vindue: "Vindue"):
        super().__init__(title="Opsætning og konti", search_enabled=False)
        self.v = app_vindue
        self.add(self.side_konti())
        self.add(self.side_programmer())
        self.forklaring_side = self.side_forklaring()
        self.add(self.forklaring_side)
        self.opdater()

    # -- konti
    def side_konti(self):
        side = Adw.PreferencesPage(title="AI-konto", icon_name="system-users-symbolic")
        g = Adw.PreferencesGroup(
            title="Hvem retter og oversætter",
            description="Talen genkendes altid lokalt. Vælg den AI-tjeneste, der retter fejl og "
                        "oversætter teksten. Et abonnement bruger dit login, en API-nøgle afregnes "
                        "pr. brug.")
        self.ai_valg = combo("Brug", AI, self.v.ind["ai"])
        self.ai_valg.connect("notify::selected", self.ai_skiftet)
        g.add(self.ai_valg)
        self.model_raekke = Adw.EntryRow(title="Model")
        self.model_raekke.connect("changed", self.model_skiftet)
        g.add(self.model_raekke)
        side.add(g)

        g = Adw.PreferencesGroup(title="Abonnementer",
                                 description="Log ind med den konto, du allerede betaler for.")
        self.claude_raekke = Adw.ActionRow(title="Claude", subtitle="Tjekker …")
        self.claude_raekke.add_prefix(Gtk.Image.new_from_icon_name("avatar-default-symbolic"))
        self.claude_knap = Gtk.Button(valign=Gtk.Align.CENTER)
        self.claude_knap.connect("clicked", self.claude_handling)
        self.claude_raekke.add_suffix(self.claude_knap)
        g.add(self.claude_raekke)
        self.chatgpt_raekke = Adw.ActionRow(title="ChatGPT", subtitle="Tjekker …")
        self.chatgpt_raekke.add_prefix(Gtk.Image.new_from_icon_name("avatar-default-symbolic"))
        self.chatgpt_knap = Gtk.Button(valign=Gtk.Align.CENTER)
        self.chatgpt_knap.connect("clicked", self.chatgpt_handling)
        self.chatgpt_raekke.add_suffix(self.chatgpt_knap)
        g.add(self.chatgpt_raekke)
        opdater = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Tjek igen",
                             valign=Gtk.Align.CENTER, css_classes=["flat"])
        opdater.connect("clicked", lambda *_: self.opdater())
        g.set_header_suffix(opdater)
        side.add(g)

        g = Adw.PreferencesGroup(
            title="API-nøgler",
            description="Gemmes i GNOME's nøglering, ikke i en fil. Lad feltet stå tomt og tryk ↵ "
                        "for at fjerne en nøgle.")
        for tjeneste, titel in (("anthropic", "Claude API-nøgle (Anthropic)"),
                                ("openai", "ChatGPT API-nøgle (OpenAI)")):
            r = Adw.PasswordEntryRow(title=titel, show_apply_button=True)
            if hent_noegle(tjeneste):
                r.set_title(titel + " – gemt")
            r.connect("apply", self.gem_noegle, tjeneste, titel)
            g.add(r)
        side.add(g)
        self.vis_model()
        return side

    def ai_skiftet(self, *_):
        self.v.ind["ai"] = self.ai_valg.koder[self.ai_valg.get_selected()]
        gem_indstillinger(self.v.ind)
        self.vis_model()
        self.v.opdater_ai()

    def vis_model(self):
        ai = self.v.ind["ai"]
        self.model_raekke.set_visible(ai != "ingen")
        self.model_raekke.set_title(f"Model – {MODEL_HJAELP.get(ai, '')}")
        self._saetter = True
        self.model_raekke.set_text(self.v.ind["modeller"].get(ai, ""))
        self._saetter = False

    def model_skiftet(self, *_):
        if getattr(self, "_saetter", False):
            return
        self.v.ind["modeller"][self.v.ind["ai"]] = self.model_raekke.get_text().strip()
        gem_indstillinger(self.v.ind)

    def gem_noegle(self, raekke, tjeneste, titel):
        try:
            gem_noegle(tjeneste, raekke.get_text().strip())
        except (OSError, GLib.Error) as e:
            self.add_toast(Adw.Toast(title=f"Kunne ikke gemme: {e}"))
            return
        gemt = bool(raekke.get_text().strip())
        raekke.set_text("")
        raekke.set_title(titel + (" – gemt" if gemt else ""))
        self.add_toast(Adw.Toast(title="Nøglen er gemt." if gemt else "Nøglen er fjernet."))
        self.v.opdater_ai()

    # -- programmer
    def side_programmer(self):
        side = Adw.PreferencesPage(title="Programmer", icon_name="system-software-install-symbolic")
        g = Adw.PreferencesGroup(title="Det skal være på maskinen",
                                 description="Mangler noget, kan du installere det herfra.")
        self.prog = {}
        for noegle, titel in (("ffmpeg", "ffmpeg – læser lyden fra videoerne"),
                              ("python", "Python-miljø – talegenkendelse og AI-forbindelser"),
                              ("modeller", "Talemodeller – ca. 1,2 GB, hentes én gang")):
            r = Adw.ActionRow(title=titel, subtitle="Tjekker …")
            ikon = Gtk.Image()
            r.add_prefix(ikon)
            knap = Gtk.Button(valign=Gtk.Align.CENTER, visible=False)
            knap.connect("clicked", self.installer, noegle)
            r.add_suffix(knap)
            g.add(r)
            self.prog[noegle] = (r, ikon, knap)
        side.add(g)
        return side

    def side_forklaring(self):
        side = Adw.PreferencesPage(title="Sådan virker det", icon_name="help-about-symbolic")
        g = Adw.PreferencesGroup()
        lbl = Gtk.Label(label=FORKLARING, use_markup=True, wrap=True, xalign=0,
                        margin_top=6, margin_bottom=6, margin_start=6, margin_end=6)
        g.add(lbl)
        side.add(g)
        return side

    # -- tjek
    def opdater(self):
        self.claude_raekke.set_subtitle("Tjekker …")
        self.chatgpt_raekke.set_subtitle("Tjekker …")
        i_baggrunden(tjek_claude, self.vis_claude)
        i_baggrunden(tjek_chatgpt, self.vis_chatgpt)
        i_baggrunden(tjek_programmer, self.vis_programmer)

    def vis_claude(self, r):
        tilstand, tekst = r if isinstance(r, tuple) else ("fejl", str(r))
        self.claude_raekke.set_subtitle(tekst)
        self.claude_tilstand = tilstand
        self.claude_knap.set_label({"mangler": "Installer", "ude": "Log ind"}.get(tilstand, "Log ind igen"))
        self.claude_knap.set_css_classes(["suggested-action"] if tilstand in ("mangler", "ude") else [])

    def vis_chatgpt(self, r):
        tilstand, tekst = r if isinstance(r, tuple) else ("fejl", str(r))
        self.chatgpt_raekke.set_subtitle(tekst)
        self.chatgpt_tilstand = tilstand
        self.chatgpt_knap.set_label({"mangler": "Installer", "ude": "Log ind"}.get(tilstand, "Log ind igen"))
        self.chatgpt_knap.set_css_classes(["suggested-action"] if tilstand in ("mangler", "ude") else [])

    def vis_programmer(self, r):
        if isinstance(r, Exception):
            return
        for noegle, (ok, tekst, knaptekst) in r.items():
            raekke, ikon, knap = self.prog[noegle]
            raekke.set_subtitle(tekst)
            ikon.set_from_icon_name("object-select-symbolic" if ok else "dialog-warning-symbolic")
            ikon.set_css_classes(["success" if ok else "warning"])
            knap.set_visible(not ok)
            knap.set_label(knaptekst)
            knap.set_css_classes(["suggested-action"])
        self.v.opdater_ai()

    # -- handlinger
    def claude_handling(self, *_):
        try:
            if getattr(self, "claude_tilstand", "") == "mangler":
                aabn_terminal("Installer Claude Code", "curl -fsSL https://claude.ai/install.sh | bash")
            else:
                aabn_terminal("Log ind på Claude", f'"{find_program("claude") or "claude"}" auth login')
        except OSError as e:
            self.add_toast(Adw.Toast(title=str(e)))
            return
        self.add_toast(Adw.Toast(title="Følg vejledningen i terminalvinduet, og tryk så ↻ her.",
                                 timeout=6))

    def chatgpt_handling(self, *_):
        try:
            if getattr(self, "chatgpt_tilstand", "") == "mangler":
                if not find_program("npm"):
                    self.add_toast(Adw.Toast(title="Codex kræver Node.js. Kør: sudo apt install npm",
                                             timeout=8))
                    return
                aabn_terminal("Installer Codex (ChatGPT)", "npm install -g @openai/codex")
            else:
                aabn_terminal("Log ind på ChatGPT", f'"{find_program("codex") or "codex"}" login')
        except OSError as e:
            self.add_toast(Adw.Toast(title=str(e)))
            return
        self.add_toast(Adw.Toast(title="Følg vejledningen i terminalvinduet, og tryk så ↻ her.",
                                 timeout=6))

    def installer(self, knap, noegle):
        if noegle == "ffmpeg":
            try:
                aabn_terminal("Installer ffmpeg", "sudo apt install -y ffmpeg")
            except OSError as e:
                self.add_toast(Adw.Toast(title=str(e)))
            return
        raekke, _, _ = self.prog[noegle]
        knap.set_sensitive(False)
        if noegle == "python":
            raekke.set_subtitle("Installerer … (et par minutter første gang)")
            kommando = ["bash", str(HER / "undertekst.sh"), "--version"]
        else:
            kommando = ["bash", str(HER / "undertekst.sh"), "--gui", "--hent-modeller"]

        def arbejde():
            p = subprocess.Popen(kommando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 text=True, env=miljoe(), stdin=subprocess.DEVNULL)
            sidste = ""
            for linje in p.stdout:
                linje = linje.strip()
                if linje.startswith("@@"):
                    try:
                        h = json.loads(linje[2:])
                    except ValueError:
                        continue
                    tekst = h.get("tekst", "")
                    if h.get("t") == "pct":
                        tekst = f"{tekst}: {h.get('v')} %"
                    if tekst:
                        GLib.idle_add(raekke.set_subtitle, tekst)
                elif linje:
                    sidste = linje
            return p.wait(), sidste

        def faerdig(r):
            knap.set_sensitive(True)
            if isinstance(r, Exception) or r[0] != 0:
                self.add_toast(Adw.Toast(title=f"Det lykkedes ikke: {r if isinstance(r, Exception) else r[1]}",
                                         timeout=8))
            i_baggrunden(tjek_programmer, self.vis_programmer)
        i_baggrunden(arbejde, faerdig)


def tjek_claude():
    program = find_program("claude")
    if not program:
        return "mangler", "Claude Code er ikke installeret."
    kode, ud = koer_kort([program, "auth", "status"])
    try:
        d = json.loads(ud[ud.index("{"):])
    except ValueError:
        return "ude", "Ikke logget ind."
    if d.get("loggedIn"):
        hvem = d.get("email") or d.get("account", {}).get("email") or "dit Claude-abonnement"
        return "inde", f"Logget ind ({hvem})."
    return "ude", "Ikke logget ind."


def tjek_chatgpt():
    program = find_program("codex")
    if not program:
        return "mangler", "Codex (ChatGPT) er ikke installeret."
    kode, ud = koer_kort([program, "login", "status"])
    if kode == 0 and "logged in" in ud.lower():
        return "inde", ud.splitlines()[-1].replace("Logged in using", "Logget ind med").strip() + "."
    return "ude", "Ikke logget ind."


def modeller_klar() -> bool:
    m = HER / "modeller"
    return (m / "silero_vad.onnx").exists() and (m / "small").is_dir() and (m / "turbo").is_dir()


def python_klar() -> bool:
    klar = HER / ".venv" / "klar"
    return VENV_PY.exists() and klar.exists() and \
        klar.stat().st_mtime >= (HER / "requirements.txt").stat().st_mtime


def tjek_programmer() -> dict:
    return {
        "ffmpeg": (bool(shutil.which("ffmpeg")),
                   "Installeret." if shutil.which("ffmpeg") else "Mangler. Kræver din adgangskode.",
                   "Installer"),
        "python": (python_klar(), "Klar." if python_klar() else "Skal installeres eller opdateres.",
                   "Installer"),
        "modeller": (modeller_klar(), "Hentet." if modeller_klar() else "Ikke hentet endnu.", "Hent"),
    }


# ---------------------------------------------------------------- hovedvinduet

class Vindue(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Undertekst", default_width=760, default_height=820)
        self.ind = laes_indstillinger()
        self.opgaver: list[Opgave] = []
        self.proces: subprocess.Popen | None = None
        self.nu: Opgave | None = None
        self.pause = False
        self.stoppet = False
        self.ai_problem = None
        self.afviste: dict[str, tuple] = {}   # fil -> (størrelse, ændret) for fejlede filer

        self.toasts = Adw.ToastOverlay()
        vis = Adw.ToolbarView()
        hoved = Adw.HeaderBar()
        menu = Gio.Menu()
        menu.append("Opsætning og konti", "app.opsaetning")
        menu.append("Ordliste med navne", "app.ordliste")
        menu.append("Sådan virker det", "app.forklaring")
        menu.append("Om Undertekst", "app.om")
        hoved.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu,
                                      tooltip_text="Menu"))
        vis.add_top_bar(hoved)

        self.banner = Adw.Banner(button_label="Opsætning")
        self.banner.connect("button-clicked", lambda *_: self.vis_opsaetning())
        vis.add_top_bar(self.banner)

        side = Adw.PreferencesPage()
        side.add(self.gruppe_videoer())
        side.add(self.gruppe_valg())
        side.add(self.gruppe_overvaag())
        self.toasts.set_child(side)
        vis.set_content(self.toasts)
        vis.add_bottom_bar(self.bundlinje())
        self.set_content(vis)

        maal = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        maal.connect("drop", self.sluppet)
        self.add_controller(maal)
        self.connect("close-request", self.lukker)

        self.opdater_ai()
        self.vis_tom()
        self.planlaeg_overvaagning()
        i_baggrunden(tjek_programmer, self.programmer_tjekket)

    # -- grupper
    def gruppe_videoer(self):
        g = Adw.PreferencesGroup(title="Videoer",
                                 description="Tilføj videoer eller mapper, eller træk dem ind i vinduet.")
        knapper = Gtk.Box(spacing=6)
        for ikon, tekst, hvad in (("document-open-symbolic", "Filer", "filer"),
                                  ("folder-open-symbolic", "Mappe", "mappe")):
            b = Gtk.Button(child=Adw.ButtonContent(icon_name=ikon, label=tekst),
                           css_classes=["flat"])
            b.connect("clicked", self.vaelg, hvad)
            knapper.append(b)
        ryd = Gtk.Button(icon_name="edit-clear-all-symbolic", tooltip_text="Fjern færdige fra listen",
                         css_classes=["flat"])
        ryd.connect("clicked", self.ryd)
        knapper.append(ryd)
        g.set_header_suffix(knapper)
        self.liste = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE, css_classes=["boxed-list"])
        g.add(self.liste)
        self.tom = Adw.ActionRow(title="Ingen videoer endnu",
                                 subtitle="Træk videoer eller mapper hertil, eller brug knapperne ovenfor.")
        self.tom.add_prefix(Gtk.Image.new_from_icon_name("video-x-generic-symbolic"))
        return g

    def gruppe_valg(self):
        g = Adw.PreferencesGroup(title="Sprog og kvalitet")
        self.v_tale = combo("Sproget, der tales", TALE, self.ind["tale"],
                            "Automatisk virker fint, men et fast valg er lidt hurtigere.")
        self.v_sprog = combo("Undertekster på", SPROG, self.ind["sprog"])
        self.v_kval = combo("Kvalitet", KVALITET, self.ind["kvalitet"])
        self.v_ai = combo("Retter og oversætter", AI, self.ind["ai"])
        for r, noegle in ((self.v_tale, "tale"), (self.v_sprog, "sprog"), (self.v_kval, "kvalitet"),
                          (self.v_ai, "ai")):
            r.connect("notify::selected", self.valg_skiftet, noegle)
            g.add(r)
        self.v_over = Adw.SwitchRow(title="Lav eksisterende undertekster om",
                                    subtitle="Ellers springes videoer med undertekster over.",
                                    active=self.ind["overskriv"])
        self.v_over.connect("notify::active", self.switch_skiftet, "overskriv")
        g.add(self.v_over)
        self.v_under = Adw.SwitchRow(title="Tag undermapper med", active=self.ind["undermapper"])
        self.v_under.connect("notify::active", self.switch_skiftet, "undermapper")
        g.add(self.v_under)
        return g

    def gruppe_overvaag(self):
        g = Adw.PreferencesGroup(
            title="Hold øje med mapper",
            description="Nye videoer i disse mapper får selv undertekster, så længe Undertekst kører. "
                        "Lukker du vinduet, arbejder den videre i baggrunden.")
        tilfoej = Gtk.Button(child=Adw.ButtonContent(icon_name="list-add-symbolic", label="Mappe"),
                             css_classes=["flat"])
        tilfoej.connect("clicked", self.vaelg, "overvaag")
        g.set_header_suffix(tilfoej)
        self.v_overvaag = Adw.SwitchRow(title="Hold øje", active=self.ind["overvaag"])
        self.v_overvaag.connect("notify::active", self.overvaag_skiftet)
        g.add(self.v_overvaag)
        self.v_interval = Adw.SpinRow.new_with_range(1, 240, 1)
        self.v_interval.set_title("Kig efter nye videoer hvert")
        self.v_interval.set_subtitle("minut")
        self.v_interval.set_value(self.ind["interval"])
        self.v_interval.connect("notify::value", self.interval_skiftet)
        g.add(self.v_interval)
        self.overvaag_gruppe = g
        self.overvaag_raekker: list[Adw.ActionRow] = []
        self.vis_overvaagede()
        return g

    def bundlinje(self):
        boks = Gtk.Box(spacing=12, margin_top=8, margin_bottom=8, margin_start=12, margin_end=12)
        self.status = Gtk.Label(xalign=0, hexpand=True, ellipsize=3, css_classes=["dim-label"])
        boks.append(self.status)
        self.k_stop = Gtk.Button(icon_name="media-playback-stop-symbolic", tooltip_text="Stop",
                                 sensitive=False)
        self.k_stop.connect("clicked", self.stop)
        self.k_pause = Gtk.Button(icon_name="media-playback-pause-symbolic", tooltip_text="Pause",
                                  sensitive=False)
        self.k_pause.connect("clicked", self.skift_pause)
        self.k_start = Gtk.Button(label="Lav undertekster", css_classes=["suggested-action", "pill"])
        self.k_start.connect("clicked", self.start)
        for k in (self.k_stop, self.k_pause, self.k_start):
            boks.append(k)
        return boks

    # -- indstillinger
    def valg_skiftet(self, raekke, _p, noegle):
        self.ind[noegle] = raekke.koder[raekke.get_selected()]
        gem_indstillinger(self.ind)
        if noegle == "ai":
            self.opdater_ai()
        if noegle in ("sprog", "overskriv"):
            self.marker_faerdige()

    def switch_skiftet(self, raekke, _p, noegle):
        self.ind[noegle] = raekke.get_active()
        gem_indstillinger(self.ind)
        if noegle == "overskriv":
            self.marker_faerdige()

    def opdater_ai(self):
        ai = self.ind["ai"]
        if self.v_ai.koder[self.v_ai.get_selected()] != ai:
            self.v_ai.set_selected(self.v_ai.koder.index(ai))
        problem = None
        if not shutil.which("ffmpeg") or not python_klar() or not modeller_klar():
            problem = "Der mangler programmer eller talemodeller."
        elif ai == "claude" and not find_program("claude"):
            problem = "Claude Code er ikke installeret."
        elif ai == "chatgpt" and not find_program("codex"):
            problem = "Codex (ChatGPT) er ikke installeret."
        elif ai == "anthropic-api" and not hent_noegle("anthropic"):
            problem = "Der er ingen API-nøgle til Claude."
        elif ai == "openai-api" and not hent_noegle("openai"):
            problem = "Der er ingen API-nøgle til ChatGPT."
        if problem and "programmer" not in problem:
            problem += " Uden den bliver det kun råtekst."
        self.ai_problem = problem
        self.banner.set_title(problem or "")
        self.banner.set_revealed(bool(problem))
        self.vis_status()

    def programmer_tjekket(self, r):
        self.opdater_ai()
        if not self.ind.get("opsat") or (isinstance(r, dict) and not all(v[0] for v in r.values())):
            self.ind["opsat"] = True
            gem_indstillinger(self.ind)
            self.vis_opsaetning()

    # -- tilføj filer
    def vaelg(self, _knap, hvad):
        d = Gtk.FileDialog(title={"filer": "Vælg videoer", "mappe": "Vælg en mappe med videoer",
                                  "overvaag": "Vælg en mappe, der skal holdes øje med"}[hvad])
        if hvad == "filer":
            filt = Gtk.FileFilter(name="Video og lyd")
            for e in sorted(VIDEO):
                filt.add_suffix(e[1:])
            filtre = Gio.ListStore.new(Gtk.FileFilter)
            filtre.append(filt)
            d.set_filters(filtre)
            d.open_multiple(self, None, self.valgt, hvad)
        else:
            d.select_folder(self, None, self.valgt, hvad)

    def valgt(self, d, res, hvad):
        try:
            if hvad == "filer":
                filer = d.open_multiple_finish(res)
                stier = [Path(filer.get_item(i).get_path()) for i in range(filer.get_n_items())]
            else:
                stier = [Path(d.select_folder_finish(res).get_path())]
        except GLib.Error:
            return
        if hvad == "overvaag":
            for s in stier:
                if str(s) not in self.ind["overvaagede"]:
                    self.ind["overvaagede"].append(str(s))
            gem_indstillinger(self.ind)
            self.vis_overvaagede()
            if not self.v_overvaag.get_active():
                self.v_overvaag.set_active(True)
            else:
                self.kig_efter_nye()
            return
        self.tilfoej(stier)

    def sluppet(self, _maal, vaerdi, _x, _y):
        stier = [Path(f.get_path()) for f in vaerdi.get_files() if f.get_path()]
        self.tilfoej(stier)
        return True

    def tilfoej(self, stier: list[Path], stille: bool = False) -> int:
        kendte = {o.fil for o in self.opgaver}
        nye = 0
        for s in stier:
            for f in find_videoer(s, self.ind["undermapper"]):
                if f in kendte:
                    continue
                o = Opgave(f)
                self.opgaver.append(o)
                kendte.add(f)
                self.liste.append(o.raekke)
                nye += 1
        if not nye and not stille:
            self.toasts.add_toast(Adw.Toast(title="Der blev ikke fundet nye videoer."))
        self.vis_tom()
        self.marker_faerdige()
        return nye

    def marker_faerdige(self):
        for o in self.opgaver:
            if o.status in (Opgave.VENTER, Opgave.SPRUNGET):
                f = None if self.ind["overskriv"] else undertekst_findes(o.fil, self.ind["sprog"])
                if f:
                    o.status, o.tekst, o.gemt = Opgave.SPRUNGET, "Har allerede undertekster", [str(f)]
                else:
                    o.status, o.tekst = Opgave.VENTER, "Venter"
                o.vis()
                self.vis_knapper(o)
        self.vis_status()

    def vis_tom(self):
        if self.opgaver and self.tom.get_parent():
            self.liste.remove(self.tom)
        elif not self.opgaver and not self.tom.get_parent():
            self.liste.append(self.tom)

    def ryd(self, *_):
        for o in list(self.opgaver):
            if o.status in (Opgave.FAERDIG, Opgave.SPRUNGET, Opgave.FEJL, Opgave.DELVIS):
                self.liste.remove(o.raekke)
                self.opgaver.remove(o)
        self.vis_tom()
        self.vis_status()

    def fjern(self, _k, o: Opgave):
        if o is self.nu:
            return
        self.liste.remove(o.raekke)
        self.opgaver.remove(o)
        self.vis_tom()
        self.vis_status()

    def vis_knapper(self, o: Opgave):
        while (barn := o.knapper.get_first_child()):
            o.knapper.remove(barn)
        if o.status in (Opgave.FAERDIG, Opgave.DELVIS, Opgave.SPRUNGET):
            for ikon, tip, fn in (("media-playback-start-symbolic", "Afspil med undertekster", self.afspil),
                                  ("document-edit-symbolic", "Åbn underteksten og ret den", self.ret),
                                  ("folder-symbolic", "Åbn mappen", self.aabn_mappe)):
                b = Gtk.Button(icon_name=ikon, tooltip_text=tip, css_classes=["flat"])
                b.connect("clicked", fn, o)
                o.knapper.append(b)
        if o.status in (Opgave.VENTER, Opgave.FEJL, Opgave.SPRUNGET, Opgave.DELVIS):
            b = Gtk.Button(icon_name="window-close-symbolic", tooltip_text="Fjern fra listen",
                           css_classes=["flat"])
            b.connect("clicked", self.fjern, o)
            o.knapper.append(b)

    # -- se og ret
    def srt_af(self, o: Opgave) -> Path | None:
        return undertekst_findes(o.fil, self.ind["sprog"]) or \
            next((Path(g) for g in o.gemt if Path(g).exists()), None)

    def afspil(self, _k, o: Opgave):
        srt = self.srt_af(o)
        video = str(o.fil)
        kommandoer = []
        if shutil.which("flatpak") and koer_kort(["flatpak", "info", "org.videolan.VLC"])[0] == 0:
            kommandoer.append(["flatpak", "run", "org.videolan.VLC"] +
                              ([f"--sub-file={srt}"] if srt else []) + [video])
        if shutil.which("vlc"):
            kommandoer.append(["vlc"] + ([f"--sub-file={srt}"] if srt else []) + [video])
        if shutil.which("mpv"):
            kommandoer.append(["mpv"] + ([f"--sub-file={srt}"] if srt else []) + [video])
        for k in kommandoer:
            try:
                subprocess.Popen(k, start_new_session=True, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                return
            except OSError:
                continue
        Gtk.FileLauncher.new(Gio.File.new_for_path(video)).launch(self, None, None)

    def ret(self, _k, o: Opgave):
        srt = self.srt_af(o)
        if not srt:
            self.toasts.add_toast(Adw.Toast(title="Der er ingen undertekst at åbne endnu."))
            return
        for editor in ("gnome-text-editor", "gedit"):
            if shutil.which(editor):
                subprocess.Popen([editor, str(srt)], start_new_session=True)
                return
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(srt))).launch(self, None, None)

    def aabn_mappe(self, _k, o: Opgave):
        Gtk.FileLauncher.new(Gio.File.new_for_path(str(o.fil))).open_containing_folder(self, None, None)

    # -- kørsel
    def start(self, *_):
        if self.proces:
            return
        self.stoppet = False
        if not any(o.status == Opgave.VENTER for o in self.opgaver):
            if not self.opgaver:
                self.vaelg(None, "mappe")
            else:
                self.toasts.add_toast(Adw.Toast(title="Alle videoer i listen har allerede undertekster."))
            return
        if not shutil.which("ffmpeg") or not python_klar() or not modeller_klar():
            self.vis_opsaetning()
            return
        self.naeste()

    def naeste(self):
        self.proces, self.nu = None, None
        if self.stoppet:
            self.vis_status()
            return
        o = next((o for o in self.opgaver if o.status == Opgave.VENTER), None)
        if not o:
            self.vis_status()
            faerdige = [x for x in self.opgaver if x.status in (Opgave.FAERDIG, Opgave.DELVIS)]
            if faerdige:
                self.besked("Undertekster er færdige",
                            f"{len(faerdige)} video(er) har fået undertekster.")
            return
        if not self.ind["overskriv"] and undertekst_findes(o.fil, self.ind["sprog"]):
            o.status, o.tekst = Opgave.SPRUNGET, "Har allerede undertekster"
            o.vis()
            self.vis_knapper(o)
            GLib.idle_add(self.naeste)
            return
        self.koer(o)

    def koer(self, o: Opgave):
        ai = self.ind["ai"]
        kommando = ["bash", str(HER / "undertekst.sh"), "--gui", "-j", "--ingen-test",
                    "--ai", ai, "-s", self.ind["sprog"], "-k", self.ind["kvalitet"],
                    "--ordliste", str(ORDLISTE)]
        model = self.ind["modeller"].get(ai, "")
        if model:
            kommando += ["--model", model]
        if self.ind["tale"]:
            kommando += ["--tale", self.ind["tale"]]
        if self.ind["overskriv"]:
            kommando.append("--overskriv")
        kommando.append(str(o.fil))
        env = miljoe()
        env["PYTHONUNBUFFERED"] = "1"
        if ai == "anthropic-api":
            env["ANTHROPIC_API_KEY"] = hent_noegle("anthropic") or ""
        elif ai == "openai-api":
            env["OPENAI_API_KEY"] = hent_noegle("openai") or ""
        try:
            self.proces = subprocess.Popen(kommando, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                                           errors="replace", env=env, start_new_session=True)
        except OSError as e:
            o.status, o.tekst = Opgave.FEJL, f"Kunne ikke starte: {e}"
            o.vis()
            GLib.idle_add(self.naeste)
            return
        self.nu = o
        o.status, o.tekst, o.andel, o.gemt, o.ai_stop, o.advarsel = Opgave.KOERER, "Starter …", 0.0, [], None, None
        o.fejltekst, o.fase = None, "lyd"
        o.vis()
        self.vis_knapper(o)
        self.vis_status()
        proces = self.proces

        def laes():
            for linje in proces.stdout:
                GLib.idle_add(self.linje, o, linje.rstrip("\n"))
            kode = proces.wait()
            GLib.idle_add(self.proces_slut, o, kode)
        threading.Thread(target=laes, daemon=True).start()

    def linje(self, o: Opgave, linje: str):
        if not linje.startswith("@@"):
            return
        try:
            h = json.loads(linje[2:])
        except ValueError:
            return
        t = h.get("t")
        grundig = self.ind["kvalitet"] == "grundig"
        omraade = ({"lyd": (0, .04), "small": (.04, .38), "turbo": (.38, .78), "ai": (.78, 1)} if grundig
                   else {"lyd": (0, .05), "small": (.05, .70), "ai": (.70, 1)})
        if t == "trin":
            o.tekst = h["tekst"]
            if h.get("fase") in omraade:
                a, b = omraade[h["fase"]]
                o.andel = max(o.andel, a + (b - a) * h.get("v", 0) / 100)
        elif t == "pct":
            tekst = h["tekst"]
            fase = "small" if "small" in tekst else "turbo" if "turbo" in tekst else None
            navn = {"small": "Lytter (første model)", "turbo": "Lytter (anden model)"}.get(fase, tekst)
            o.tekst = f"{navn}: {h['v']} %"
            if fase in omraade:
                a, b = omraade[fase]
                o.andel = max(o.andel, a + (b - a) * h["v"] / 100)
        elif t == "info":
            o.info = h["tekst"]
        elif t == "gemt":
            if h["fil"] not in o.gemt:
                o.gemt.append(h["fil"])
        elif t == "ai_stop":
            o.ai_stop = h["tekst"]
        elif t == "advarsel":
            o.advarsel = h["tekst"]
        elif t in ("fil_fejl", "fejl"):
            o.fejltekst = h["tekst"]
        o.vis()
        self.vis_status()

    def proces_slut(self, o: Opgave, kode: int):
        if self.stoppet:
            o.status, o.tekst = Opgave.VENTER, "Stoppet. Det færdige er gemt, og den fortsætter derfra."
        elif o.fejltekst:
            o.status, o.tekst = Opgave.FEJL, o.fejltekst
            try:
                st = o.fil.stat()
                self.afviste[str(o.fil)] = (st.st_size, st.st_mtime)
            except OSError:
                pass
        elif o.ai_stop or o.advarsel:
            o.status = Opgave.DELVIS
            o.tekst = "Kun råtekst: " + (o.ai_stop or o.advarsel)
            if o.ai_stop:
                self.toasts.add_toast(Adw.Toast(title=f"{AI_KORT[self.ind['ai']]} kunne ikke bruges: "
                                                      f"{o.ai_stop}", timeout=10))
        elif kode != 0:
            o.status, o.tekst = Opgave.FEJL, f"Stoppede uventet (kode {kode})."
        else:
            o.status = Opgave.FAERDIG
            o.tekst = "Færdig" + (f" · {getattr(o, 'info', '')}" if getattr(o, "info", "") else "")
            if not self.is_active():
                self.besked("Undertekst færdig", o.fil.name)
        o.andel = 1.0
        o.vis()
        self.vis_knapper(o)
        self.naeste()

    def skift_pause(self, *_):
        if not self.proces:
            return
        self.pause = not self.pause
        try:
            os.killpg(self.proces.pid, signal.SIGSTOP if self.pause else signal.SIGCONT)
        except OSError:
            pass
        self.k_pause.set_icon_name("media-playback-start-symbolic" if self.pause
                                   else "media-playback-pause-symbolic")
        self.k_pause.set_tooltip_text("Fortsæt" if self.pause else "Pause")
        self.vis_status()

    def stop(self, *_):
        if not self.proces:
            return
        self.stoppet = True
        try:
            if self.pause:
                os.killpg(self.proces.pid, signal.SIGCONT)
                self.pause = False
            os.killpg(self.proces.pid, signal.SIGINT)
        except OSError:
            pass

    def vis_status(self):
        koerer = self.proces is not None
        self.k_start.set_sensitive(not koerer)
        self.k_pause.set_sensitive(koerer)
        self.k_stop.set_sensitive(koerer)
        venter = sum(o.status == Opgave.VENTER for o in self.opgaver)
        faerdige = sum(o.status in (Opgave.FAERDIG, Opgave.SPRUNGET) for o in self.opgaver)
        dele = []
        if koerer and self.nu:
            dele.append(("Pause: " if self.pause else "Arbejder på ") + self.nu.fil.name)
        if venter:
            dele.append(f"{venter} venter")
        if faerdige:
            dele.append(f"{faerdige} færdige")
        if self.v_overvaag.get_active() and self.ind["overvaagede"]:
            dele.append("holder øje")
        dele.append(f"AI: {AI_KORT[self.ind['ai']]}")
        self.status.set_text(" · ".join(dele))

    def besked(self, titel: str, tekst: str):
        n = Gio.Notification.new(titel)
        n.set_body(tekst)
        self.get_application().send_notification(None, n)

    # -- hold øje
    def vis_overvaagede(self):
        for r in self.overvaag_raekker:
            self.overvaag_gruppe.remove(r)
        self.overvaag_raekker = []
        for sti in self.ind["overvaagede"]:
            r = Adw.ActionRow(title=GLib.markup_escape_text(Path(sti).name),
                              subtitle=GLib.markup_escape_text(sti))
            r.add_prefix(Gtk.Image.new_from_icon_name("folder-symbolic"))
            b = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Hold ikke længere øje",
                           css_classes=["flat"], valign=Gtk.Align.CENTER)
            b.connect("clicked", self.fjern_overvaaget, sti)
            r.add_suffix(b)
            self.overvaag_gruppe.add(r)
            self.overvaag_raekker.append(r)

    def fjern_overvaaget(self, _k, sti):
        self.ind["overvaagede"].remove(sti)
        gem_indstillinger(self.ind)
        self.vis_overvaagede()

    def overvaag_skiftet(self, *_):
        self.ind["overvaag"] = self.v_overvaag.get_active()
        gem_indstillinger(self.ind)
        self.planlaeg_overvaagning()
        if self.ind["overvaag"]:
            if not self.ind["overvaagede"]:
                self.vaelg(None, "overvaag")
            else:
                self.kig_efter_nye()
        self.vis_status()

    def interval_skiftet(self, *_):
        self.ind["interval"] = int(self.v_interval.get_value())
        gem_indstillinger(self.ind)
        self.planlaeg_overvaagning()

    def planlaeg_overvaagning(self):
        if getattr(self, "ur", None):
            GLib.source_remove(self.ur)
            self.ur = None
        app = self.get_application()
        if self.ind["overvaag"]:
            self.ur = GLib.timeout_add_seconds(int(self.ind["interval"] * 60), self.kig_efter_nye)
            if not getattr(self, "holdt", False):
                app.hold()
                self.holdt = True
        elif getattr(self, "holdt", False):
            app.release()
            self.holdt = False

    def kig_efter_nye(self):
        if not self.ind["overvaag"]:
            return False
        nu = time.time()
        kendte = {o.fil for o in self.opgaver}
        nye = []
        for sti in self.ind["overvaagede"]:
            for f in find_videoer(Path(sti), self.ind["undermapper"]):
                try:
                    st = f.stat()
                except OSError:
                    continue
                # Spring filer over, der stadig kopieres, og filer, der fejlede uændret.
                if (f in kendte or st.st_size == 0 or nu - st.st_mtime < 120
                        or self.afviste.get(str(f)) == (st.st_size, st.st_mtime)
                        or undertekst_findes(f, self.ind["sprog"])):
                    continue
                nye.append(f)
        # Videoer, der kun fik råtekst, fordi AI-tjenesten var væk, prøves igen.
        for o in self.opgaver:
            if o.status == Opgave.DELVIS and o.ai_stop:
                o.status, o.tekst = Opgave.VENTER, "Prøver igen"
                o.vis()
        if nye:
            self.tilfoej(nye, stille=True)
        if not self.proces and any(o.status == Opgave.VENTER for o in self.opgaver):
            self.start()
        return True

    # -- dialoger
    def vis_opsaetning(self):
        d = Opsaetning(self)
        d.connect("closed", lambda *_: (self.opdater_ai()))
        d.present(self)
        return d

    def vis_ordliste(self):
        d = Adw.Dialog(title="Ordliste med navne", content_width=520, content_height=520)
        vis = Adw.ToolbarView()
        hoved = Adw.HeaderBar()
        gem = Gtk.Button(label="Gem", css_classes=["suggested-action"])
        hoved.pack_end(gem)
        vis.add_top_bar(hoved)
        boks = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin_top=8,
                       margin_bottom=12, margin_start=12, margin_end=12)
        boks.append(Gtk.Label(
            label="Navne og fagord, som AI-tjenesten altid skal stave sådan. Én pr. linje, gerne med "
                  "oversættelse, f.eks.\n<tt>James Burke</tt>\n<tt>Industrial Revolution = den industrielle "
                  "revolution</tt>", use_markup=True, wrap=True, xalign=0))
        tekst = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, monospace=True, top_margin=6,
                             bottom_margin=6, left_margin=6, right_margin=6)
        try:
            tekst.get_buffer().set_text(ORDLISTE.read_text(encoding="utf-8"))
        except OSError:
            pass
        rul = Gtk.ScrolledWindow(child=tekst, vexpand=True, css_classes=["card"])
        boks.append(rul)
        boks.append(Gtk.Label(label="Gælder videoer, der ikke er rettet endnu. Brug “Lav eksisterende "
                                    "undertekster om” for at lave færdige om.",
                              wrap=True, xalign=0, css_classes=["dim-label", "caption"]))
        vis.set_content(boks)
        d.set_child(vis)

        def gem_klik(*_):
            b = tekst.get_buffer()
            KONFIG.mkdir(parents=True, exist_ok=True)
            ORDLISTE.write_text(b.get_text(b.get_start_iter(), b.get_end_iter(), False).strip() + "\n",
                                encoding="utf-8")
            d.close()
            self.toasts.add_toast(Adw.Toast(title="Ordlisten er gemt."))
        gem.connect("clicked", gem_klik)
        d.present(self)

    def lukker(self, *_):
        if self.proces or self.ind["overvaag"]:
            # Arbejder videre i baggrunden; åbn igen fra programmenuen.
            self.set_visible(False)
            if self.proces:
                self.besked("Undertekst arbejder videre",
                            "Vinduet er lukket, men underteksterne laves færdige i baggrunden.")
            return True
        return False


# ---------------------------------------------------------------- appen

class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)
        for navn, fn in (("opsaetning", lambda *_: self.vindue().vis_opsaetning()),
                         ("ordliste", lambda *_: self.vindue().vis_ordliste()),
                         ("forklaring", self.forklaring),
                         ("om", self.om),
                         ("afslut", lambda *_: self.afslut())):
            a = Gio.SimpleAction.new(navn, None)
            a.connect("activate", fn)
            self.add_action(a)
        self.set_accels_for_action("app.afslut", ["<Control>q"])

    def vindue(self) -> Vindue:
        v = self.get_active_window()
        if not v:
            v = Vindue(self)
        return v

    def do_activate(self):
        v = self.vindue()
        v.set_visible(True)
        v.present()

    def do_open(self, filer, _n, _hint):
        v = self.vindue()
        v.present()
        v.tilfoej([Path(f.get_path()) for f in filer if f.get_path()])

    def afslut(self):
        v = self.get_active_window()
        if v and v.proces:
            v.stop()
        self.quit()

    def forklaring(self, *_):
        d = self.vindue().vis_opsaetning()
        d.set_visible_page(d.forklaring_side)

    def om(self, *_):
        d = Adw.AboutDialog(application_name="Undertekst", application_icon=APP_ID,
                            version=self.motor_version(),
                            comments="Laver undertekster til film og hele mapper. Talen genkendes "
                                     "lokalt; Claude eller ChatGPT retter og oversætter.")
        d.present(self.vindue())

    @staticmethod
    def motor_version() -> str:
        for linje in MOTOR.read_text(encoding="utf-8").splitlines():
            if linje.startswith("VERSION ="):
                return linje.split('"')[1]
        return ""


if __name__ == "__main__":
    sys.exit(App().run(sys.argv))
