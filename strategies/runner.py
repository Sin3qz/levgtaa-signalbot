# -*- coding: utf-8 -*-
"""
levGTAA — LIVE-Runner.

Vertrag fuer main.py:  run_strategy() -> (signal, ntfy_text, discord_text)
    signal None            -> nur Discord-Tagesstatus (kein ntfy)
    signal "BUY"/"SELL"/"SWITCH"/"HOLD"/"NOCHANGE" -> Monatswechsel-Meldung (ntfy IMMER, auch ohne Aenderung)
        BUY = aus Cash investiert, SELL = alles Cash, SWITCH = andere Bausteine,
        HOLD = gleiche Bausteine, Gewichte aendern sich um >= 0,5 Pp., NOCHANGE = nichts zu tun
    signal "Error"         -> Fehlertext

ntfy-Zeitpunkt: am 1. NYSE-Handelstag des Monats (morgens), Entscheidung auf den Schluss-
kursen des letzten Handelstags des Vormonats. Genau EINE Meldung je Monat (Zustand in
notify_state_levgtaa.json). Nur mit frischen Daten; fehlen Daten, holt der naechste Lauf
die Meldung nach (max. NTFY_LATE_DAYS Tage, als "verspaetet" gekennzeichnet).

Bitcoin (ab 31.10.2026): handelt auch am Wochenende. Am Entscheidungstag zaehlt fuer Bitcoin der juengste
ABGESCHLOSSENE Tagesschluss (Yahoo BTC-USD, UTC-Tag) vor dem Handelstag – z. B. Sonntag, wenn am Montag gehandelt
wird. Die Historie bleibt auf NYSE-Handelstagen (SMA-Laengen und Momentum-Fenster wie im Backtest); ersetzt wird nur
der Bitcoin-Wert der Entscheidungszeile. Bis dieser Tagesschluss vorliegt, ist das Monatssignal vorlaeufig
(btcFinal = false) und es geht keine ntfy-Meldung raus. Fehlt er am Handelstag um 11 Uhr UTC noch, zaehlt der
juengste vorhandene Tagesschluss als Ersatz (btcFallback = true, in der Meldung als ERSATZ gekennzeichnet).
"""
import numpy as np
import pandas as pd

from . import common as U
from . import yahoo_compat as YC
from . import momentum_core as MC
from .constants import (STRAT_NAME, STRAT_LONG, STRAT_KEY, ASSETS, RANKINGS, SMA_SHORT, SMA_LONG,
                        TILT, VT_TARGET, VT_WINDOWS, GRID_START, HISTORY_START, TRY_COUNT,
                        NTFY_LATE_DAYS, INFO_FOOTER, MIN_ROWS, PARAM_SWITCH, OLD_PARAMS, SIGNAL_SWITCH)

STATUS_FILE = f"status_{STRAT_KEY}.json"
NOTIFY_FILE = f"notify_state_{STRAT_KEY}.json"
HISTORY_FILE = f"history_{STRAT_KEY}.txt"
AL = list(ASSETS.keys())
PENDING_STATE = {}


def mark_error(e):
    """Lauf fehlgeschlagen: Status als needsRetry markieren (letzter gueltiger Stand bleibt)."""
    U.mark_status_error(STATUS_FILE, e)


def commit_notify_state():
    """Nach erfolgreichem ntfy-Push aufrufen: Monatsmeldung als gesendet markieren."""
    if PENDING_STATE:
        U.save_json(NOTIFY_FILE, dict(PENDING_STATE))
LEV = np.array([ASSETS[a]["leverage"] for a in AL], float)
BTC_COL = AL.index("BTC")


# ==========================================================================
#  Daten
# ==========================================================================
ALT = {m["signal"]: m["signal_old"] for m in ASSETS.values() if m.get("signal_old")}   # neue Reihe -> bisherige Reihe
SIG_OLD = {}          # Baustein -> bisherige Signalreihe auf dem Gitter (Entscheidungen vor SIGNAL_SWITCH); von prepare gesetzt
SIG_SOURCE = {}       # Baustein -> heute verwendeter Signal-Ticker (+ Ersatz-Kennzeichen); von prepare gesetzt
SIG_OLD_T = {}        # Baustein -> Ticker der Reihe in SIG_OLD (Altreihe, oder die neue, wenn die Altreihe fehlt)


class Raw(dict):
    """Kursreihen je Ticker; .adj = Pruefabruf der Dividendenbereinigung je neuer Signalreihe (U.adj_check)."""
    adj = None


def load_data(fetch=U.fetch_close, adj_fetch=U._download_adj_frame):
    """Alle Reihen laden. Fuer Bausteine mit Rueckfallebene (QQQ <-> ^NDX) bricht ein Ladefehler nicht ab, solange
    eine der beiden Reihen da ist (prepare waehlt dann die verfuegbare und meldet den Ersatz). Fuer die neuen
    (dividendenbereinigten) Signalreihen zusaetzlich ein Pruefabruf mit unbereinigtem Kurs und Ausschuettungen."""
    tickers = sorted({m["signal"] for m in ASSETS.values()} | {m["ret"] for m in ASSETS.values()} | set(ALT.values()))
    pair = {**{k: v for k, v in ALT.items()}, **{v: k for k, v in ALT.items()}}
    raw = {}
    for t in tickers:
        try:
            raw[t] = fetch(t, TRY_COUNT)
        except Exception as e:
            if t not in pair:
                raise
            print(f"{t} nicht geladen ({e}) – Rueckfallebene {pair[t]}")
            raw[t] = None
    for a, b in ALT.items():
        if raw.get(a) is None and raw.get(b) is None:
            raise RuntimeError(f"Weder {a} noch {b} geladen.")
    out = Raw(raw); out.adj = {}
    for t in ALT:
        if raw.get(t) is not None and adj_fetch is not None:
            try:
                out.adj[t] = adj_fetch(t)
            except Exception as e:
                print(f"Pruefabruf Bereinigung {t} fehlgeschlagen ({e})")
                out.adj[t] = None
    return out


def prepare(raw):
    global SIG_OLD, SIG_SOURCE, SIG_OLD_T
    prev_first = U.load_json(STATUS_FILE).get("firstDates", {})         # Erkennung abgeschnittener Yahoo-Antworten
    grid0 = U.build_grid(GRID_START)
    use, fresh, warns, fb_warns, fr = {}, True, [], [], {}
    for a in AL:                                                        # 1) Signalreihe je Baustein waehlen (Rueckfallebene)
        m = ASSETS[a]; t = m["signal"]
        if not m.get("signal_old"):
            use[a] = t; continue
        kw = dict(us_market=True, index_level=False, min_rows=MIN_ROWS, prev_first=prev_first.get(t))
        kwo = dict(us_market=True, index_level=m["signal_old"].startswith("^"), min_rows=MIN_ROWS,
                   prev_first=prev_first.get(m["signal_old"]))
        adjd = getattr(raw, "adj", None)                                 # nur nach load_data (Tests mit eigenem dict: ohne)
        adj = U.adj_check(f"{m['short']} ({t})", adjd.get(t), raw.get(t)) if (adjd is not None and t in adjd and raw.get(t) is not None) else None
        pk = U.pick_signal(m["short"], (t, raw.get(t)), (m["signal_old"], raw.get(m["signal_old"])), grid0, kw, kwo, adj=adj)
        use[a] = t if pk["ticker"] == "new" else m["signal_old"]
        fr.update(pk["fr"]); fresh &= pk["fresh"]
        (fb_warns if pk["fallback"] else warns).extend(pk["warns"])
        SIG_SOURCE[a] = dict(ticker=use[a], fallback=pk["fallback"], reason=pk["reason"])
    grid = U.build_grid(GRID_START, us_series=[raw[use[a]] for a in AL if not ASSETS[a].get("crypto")])
    P = pd.DataFrame({a: U.oncal(raw[use[a]], grid) for a in AL})
    SIG_OLD, SIG_OLD_T = {}, {}
    for a in AL:                                                        # Altreihe fuer Entscheidungen vor SIGNAL_SWITCH
        o = ASSETS[a].get("signal_old")
        if o:
            if raw.get(o) is not None:
                SIG_OLD[a] = U.oncal(raw[o], grid)
                SIG_OLD_T[a] = o
            else:
                SIG_OLD[a] = P[a]
                SIG_OLD_T[a] = use[a]
                warns.append(f"{ASSETS[a]['short']}: {o} nicht geladen – Entscheidungen vor {U.de(pd.Timestamp(SIGNAL_SWITCH))} "
                             f"mit {use[a]} nachgerechnet (Anzeige der Historie, heutiges Signal unberührt)")
    ret_t = {a: (use[a] if ASSETS[a]["ret"] == ASSETS[a]["signal"] else ASSETS[a]["ret"]) for a in AL}
    RET = pd.DataFrame({a: U.oncal(raw[ret_t[a]], grid).pct_change() * ASSETS[a]["leverage"] for a in AL})
    for a in AL:                                                        # 2) uebrige Reihen pruefen wie bisher
        m = ASSETS[a]
        for t in {use[a], ret_t[a]} - set(fr):
            f, last, w = U.check_series(f"{m['short']} ({t})", raw[t], grid,
                                        us_market=not m.get("crypto", False), crypto=m.get("crypto", False),
                                        index_level=t.startswith("^"), min_rows=MIN_ROWS, prev_first=prev_first.get(t))
            fr[t] = {"last": last, "fresh": f}
            fresh &= f
            warns += w
    return grid, P, RET, (not fresh), fb_warns + sorted(set(warns)), fr


# ==========================================================================
#  Berechnung
# ==========================================================================
def btc_series(raw):
    """Bitcoin-Tagesschluesse inkl. Wochenende (Yahoo BTC-USD, Datum = UTC-Tag)."""
    s = raw[ASSETS["BTC"]["signal"]].dropna()
    s.index = pd.DatetimeIndex(pd.to_datetime(s.index)).tz_localize(None).normalize()
    return s[~s.index.duplicated(keep="last")].sort_index()


BTC_FALLBACK_UTC_HOUR = 11   # fehlt der Ziel-Tagesschluss am Handelstag um 11 Uhr UTC noch, gilt der juengste vorhandene (Ersatz)


def btc_for_trade(btc, trade, now_utc=None):
    """Bitcoin-Wert fuer eine Entscheidung mit Handel am NYSE-Tag `trade`: juengster ABGESCHLOSSENER Tagesschluss
    (UTC-Tag) vor dem Handelstag. Die laufende Tageskerze zaehlt nie. -> (wert, datum, endgueltig, ersatz) oder None.
    endgueltig = der Tagesschluss vom Vortag des Handels liegt vor (spaeter kommt fuer diesen Handel nichts Neueres)
    oder er fehlt am Handelstag um BTC_FALLBACK_UTC_HOUR Uhr UTC noch (ersatz = True: dann zaehlt der juengste
    vorhandene, damit das Monatssignal nicht ewig vorlaeufig bleibt und die ntfy-Meldung nie kaeme)."""
    now = pd.Timestamp.now(tz="UTC") if now_utc is None else pd.Timestamp(now_utc)
    now = now.tz_localize("UTC") if now.tzinfo is None else now.tz_convert("UTC")
    today_utc = now.normalize().tz_localize(None)
    target = pd.Timestamp(trade).normalize() - pd.Timedelta(days=1)
    s = btc[(btc.index < today_utc) & (btc.index <= target)]
    if s.empty:
        return None
    complete = bool(s.index[-1] >= target)
    fallback = (not complete) and now.tz_localize(None) >= pd.Timestamp(trade).normalize() + pd.Timedelta(hours=BTC_FALLBACK_UTC_HOUR)
    return float(s.iloc[-1]), s.index[-1].date(), complete or fallback, fallback


def btc_override(P, i, btc, now_utc=None):
    """Kursreihe bis Zeile i, in der nur der Bitcoin-Wert der Zeile i durch den juengsten abgeschlossenen
    Tagesschluss vor dem Handelstag ersetzt ist. -> (P_i, info) mit info = {date, final, value} oder None."""
    idx = P.index
    trade = idx[i + 1] if i + 1 < len(idx) else pd.Timestamp(U.next_session_after(idx[i].date()))
    v = btc_for_trade(btc, trade, now_utc) if btc is not None and pd.notna(P.iat[i, BTC_COL]) else None
    if v is None:
        return P.iloc[:i + 1], None
    val, d, final, fallback = v
    info = dict(date=d, final=final, fallback=fallback, value=val, trade=pd.Timestamp(trade).date())
    if d == idx[i].date():                                     # Tagesschluss des Entscheidungstags selbst: steht schon in P
        return P.iloc[:i + 1], info
    # sonst ersetzen – auch wenn d VOR dem Entscheidungstag liegt (dessen Schluss fehlt noch bzw. laeuft noch): P haette
    # dort sonst den Freitagswert (Wochenende verworfen) oder die laufende Kerze, angezeigt wuerde aber d
    Pi = P.iloc[:i + 1].copy()
    Pi.iat[i, BTC_COL] = val
    return Pi, info


def params_for(day):
    """(Ranglisten, SMA_LONG, SMA_SHORT) fuer eine Entscheidung am Tag `day`: ab PARAM_SWITCH die aktuellen, davor OLD_PARAMS."""
    return (RANKINGS, SMA_LONG, SMA_SHORT) if pd.Timestamp(day) >= pd.Timestamp(PARAM_SWITCH) else OLD_PARAMS


def _signal_frame(P, old):
    """Kursreihe fuer Entscheidungen vor SIGNAL_SWITCH: Bausteine mit Altreihe (^NDX) ersetzt, Rest (inkl. Bitcoin-
    Ersatzwert einer Entscheidungszeile) wie in P."""
    if not old or not SIG_OLD:
        return P
    Q = P.copy()
    for a, s_ in SIG_OLD.items():
        Q[a] = s_.reindex(P.index).values
    return Q


def signals_for(P, day):
    """Kursreihen und Ticker je Baustein, mit denen die Entscheidung am Tag `day` gerechnet wird (vor SIGNAL_SWITCH die
    Altreihen) -> (P_day, {Baustein: Ticker}). Fuer Anzeigen/Erklaerungen ausserhalb des Bots (Dashboard)."""
    old = pd.Timestamp(day) < pd.Timestamp(SIGNAL_SWITCH)
    tick = {a: (SIG_OLD_T[a] if (old and a in SIG_OLD_T) else SIG_SOURCE.get(a, {}).get("ticker", ASSETS[a]["signal"])) for a in AL}
    return _signal_frame(P, old), tick


def _weights(P, rows):
    """MC.decision_weights mit den je Entscheidungsdatum gueltigen Parametern (PARAM_SWITCH) und Signalreihen
    (SIGNAL_SWITCH: davor ^NDX, ab dann QQQ). Die Detailwerte je Rangliste stehen nach Position (a, b) unter den
    aktuellen Namen, damit alle Auswertungen gleich bleiben."""
    rows = np.asarray(rows, int); day = P.index[rows]; names = list(RANKINGS)
    newp = day >= pd.Timestamp(PARAM_SWITCH); news = day >= pd.Timestamp(SIGNAL_SWITCH)
    W = np.zeros((len(rows), P.shape[1])); det = {"P1": np.zeros((len(rows), P.shape[1])), "per_ranking": {}}
    groups = ((~newp & ~news, OLD_PARAMS, True), (newp & ~news, (RANKINGS, SMA_LONG, SMA_SHORT), True),
              (~newp & news, OLD_PARAMS, False), (newp & news, (RANKINGS, SMA_LONG, SMA_SHORT), False))
    for sel, (rk, Ls, K), old in groups:
        if not sel.any():
            continue
        Wg, dg = MC.decision_weights(_signal_frame(P, old), rows[sel], rk, Ls, K, TILT)
        W[sel] = Wg; det["P1"][sel] = dg["P1"]
        for pos, d in enumerate(dg["per_ranking"].values()):
            tgt = det["per_ranking"].setdefault(names[pos], {})
            for f, arr in d.items():
                arr = np.asarray(arr, float)
                if f not in tgt:
                    tgt[f] = np.full((len(rows),) + arr.shape[1:], np.nan)
                tgt[f][sel] = arr
    return W, det


def compute(P, RET, btc=None, now_utc=None, rows=None):
    """Entscheidungen fuer `rows` (Standard: alle Monatsletzten ab HISTORY_START). Mit `btc` (btc_series) zaehlt fuer
    Bitcoin je Entscheidung der juengste abgeschlossene Tagesschluss vor dem Handelstag; jede Entscheidung wird dann mit
    ihrer eigenen Kursreihe gerechnet (nur ihre Bitcoin-Zeile ersetzt, die Historie bleibt unveraendert).
    -> rows, W (vor Vol-Target), sc, WF (Zielquoten), det, btc_info (je Entscheidung oder None)"""
    idx = P.index
    if rows is None:
        flags = U.month_end_flags(idx)
        rows = np.where(flags & (idx >= pd.Timestamp(HISTORY_START)))[0]
    rows = np.asarray(rows, int)
    W, det = _weights(P, rows)
    info = [None] * len(rows)
    if btc is not None:
        for k, i in enumerate(rows):
            Pi, inf = btc_override(P, i, btc, now_utc)
            info[k] = inf
            if inf is None or inf["date"] == idx[i].date():
                continue
            Wi, di = _weights(Pi, [i])
            W[k] = Wi[0]
            det["P1"][k] = di["P1"][0]
            for name in det["per_ranking"]:
                for f in ("W", "P1", "EL", "MOM"):
                    det["per_ranking"][name][f][k] = di["per_ranking"][name][f][0]
    sc = MC.vt_scale(RET.values, rows, W, VT_TARGET, VT_WINDOWS)
    WF = W * sc[:, None]
    return rows, W, sc, WF, det, info


def live_indicators(P, i):
    """Anzeige-Kennzahlen am Tag i: MoM je Rangliste und Mittel, Trend = Mittel SMA_SHORT/SMA_L-1."""
    out = {}
    for a in AL:
        p = P[a].values[: i + 1]
        moms = []
        for months in RANKINGS.values():
            v = np.mean([p[-1] / p[-1 - 21 * m] - 1 if len(p) > 21 * m else np.nan for m in months])
            moms.append(v)
        smaK = np.mean(p[-SMA_SHORT:]) if len(p) >= SMA_SHORT else np.nan
        tr = [smaK / np.mean(p[-L:]) - 1 for L in SMA_LONG if len(p) >= L]
        out[a] = dict(mom_a=moms[0], mom_b=moms[1], mom=np.nanmean(moms) if not all(np.isnan(moms)) else np.nan,
                      trend=float(np.mean(tr)) if tr else np.nan)
    return out


# ==========================================================================
#  Nachricht
# ==========================================================================
def _alloc_lines(w, bullet="•"):
    lines = []
    for k in np.argsort(-w):
        if w[k] > U.W_EPS:
            a = AL[k]
            lines.append(f"{bullet} {U.w1(w[k]):>5}  {ASSETS[a]['leverage']}x {ASSETS[a]['display']}")
    cash = 1 - w[w > U.W_EPS].sum()
    if cash > 0.0005:
        lines.append(f"{bullet} {U.w1(cash):>5}  Cash")
    return lines


def _delta_lines(w_new, w_old):
    out = []
    for k in np.argsort(-(np.abs(w_new - w_old))):
        d = w_new[k] - w_old[k]
        if abs(d) >= 0.005:
            out.append(f"  {ASSETS[AL[k]]['short']}: {U.w1(w_old[k])} -> {U.w1(w_new[k])}")
    c_old, c_new = 1 - w_old.sum(), 1 - w_new.sum()
    if abs(c_new - c_old) >= 0.005:
        out.append(f"  Cash: {U.w1(c_old)} -> {U.w1(c_new)}")
    return out


def _sig_rows(ind, w):
    order = sorted(AL, key=lambda a: -(ind[a]["mom"] if ind[a]["mom"] == ind[a]["mom"] else -9))
    rows = [[ASSETS[a]["short"], U.pct0(ind[a]["mom"]), U.pct0(ind[a]["trend"]),
             (U.w1(w[AL.index(a)]) if w[AL.index(a)] > U.W_EPS else "–")] for a in order]
    return order, rows


def _change_type(w_new, w_old):
    s_new = {a for a, x in zip(AL, w_new) if x > U.W_EPS}
    s_old = {a for a, x in zip(AL, w_old) if x > U.W_EPS}
    if s_new == s_old:
        return "HOLD"
    if not s_new:
        return "SELL"
    if not s_old:
        return "BUY"
    return "SWITCH"


HEAD = {"BUY": "🟢 BUY — neu investiert", "SELL": "🔴 SELL — alles in Cash", "SWITCH": "🔄 UMSCHICHTUNG",
        "HOLD": "🔁 Gleiche Bausteine — Gewichte anpassen", "NOCHANGE": "⚪ KEINE ÄNDERUNG zum Vormonat"}


def _shift(c):
    """Hinweis, wenn der Handel wegen eines deutschen Boersenfeiertags spaeter als am US-Handelstag ist."""
    return (f"; US-Handelstag {U.de(c['trade_us'])}, deutsche Börsen zu" if c.get("trade_us") and c["trade_us"] != c["trade"] else "")


def build_messages(ctx):
    c = ctx
    L = []
    fbl = (["⚠️ Signal mit ERSATZREIHE: " + ", ".join(f"{n} aus {u} statt {t}" for n, u, t in c["fb"])
            + ". Der Bot prüft stündlich weiter; ergibt die echte Reihe ein anderes Ziel, kommt eine KORREKTUR-Meldung.", ""]
           if c.get("fb") else [])
    if c["signal"] == "CORRECTION":
        L += [f"🔔 {STRAT_NAME} — KORREKTUR Monatssignal (Schluss {U.de(c['dec'])})",
              "Die letzte Meldung beruhte auf einer Ersatzreihe. Mit der echten Signalreihe ergibt sich ein anderes Ziel:",
              f"Heute handeln ({U.de(c['today'])}).", "", "Richtige Zielgewichte:"] + _alloc_lines(c["w"])
        L += ["Änderung ggü. der letzten Meldung:"] + _delta_lines(c["w"], c["w_sent"])
    elif c["signal"]:
        late = f" (verspätet; regulär {U.de(c['trade'])})" if c["late"] else ""
        dl = _delta_lines(c["w"], c["w_prev"])
        head = HEAD[c["signal"]]
        L += [f"🔔 {STRAT_NAME} — MONATSWECHSEL{late}", head,
              (f"Heute handeln ({U.de(c['today'])}), Signal: Schluss {U.de(c['dec'])}" if c["late"] else f"Handeln am {U.de(c['trade'])} (Signal: Schluss {U.de(c['dec'])}{_shift(c)})"),
              (f"Bitcoin: ERSATZ – Tagesschluss {U.de(c['btc_date'])} (UTC); der vom {U.de(c['btc_target'])} fehlt bei Yahoo noch" if c.get("btc_fallback")
               else f"Bitcoin: Tagesschluss {U.de(c['btc_date'])} (UTC, letzter vor dem Handel)") if c.get("btc_date") else None, ""]
        L += ["Neue Zielgewichte:"] + _alloc_lines(c["w"])
        L += ["Änderung ggü. Vormonat:"] + (dl if dl else ["  keine (< 0,5 Pp.)"])
        L += [""] + fbl
    else:
        L += fbl
        if c.get("pend_dec"):
            L += [f"⏳ Monatssignal (Schluss {U.de(c['pend_dec'])}) AUSSTEHEND — Kursdaten fehlen/veraltet, Retry läuft.",
                  f"Handel regulär am {U.de(c['pend_trade'])}; die ntfy-Meldung kommt, sobald die Daten da sind (ggf. „verspätet“).",
                  "Bis dahin gilt noch:", ""]
        if not c.get("btc_final", True) and c["today"] <= c["trade"]:
            L += [f"⏳ Monatssignal VORLÄUFIG: Bitcoin zählt mit dem Tagesschluss vom {U.de(c['btc_target'])} (UTC, letzter vor dem Handel); "
                  f"bisher {U.de(c['btc_date'])}. Endgültig ab {U.de(c['btc_target'] + pd.Timedelta(days=1))} früh, ntfy am Handelstag.", ""]
        L += [f"📊 {STRAT_LONG} — Tagesstatus", f"Ziel {'ab' if c['today'] < c['trade'] else 'seit'} {U.de(c['trade'])} (Signal {U.de_short(c['dec'])}"
              + (f", Bitcoin {U.de_short(c['btc_date'])}" if c.get("btc_date") else "") + "):"]
        L += _alloc_lines(c["w"])
    vw = "/".join(str(x) for x in VT_WINDOWS)
    L += [f"Vola-Cap {VT_TARGET*100:.0f}% (gehebelt, {vw} T):",
          f"  Signal-Portfolio {'/'.join(f'{v*100:.0f}' for v in c['vol_pre'])}% → Faktor {c['vt']:.2f}",
          f"  Ist-Portfolio heute {'/'.join(f'{v*100:.0f}' for v in c['vol_now'])}% (Ø {np.mean(c['vol_now'])*100:.0f}%)",
          f"Nächstes Signal: Schluss {U.de_short(c['next_dec'])} → Handel {U.de(c['next_trade'])}" if c["next_dec"] else ""]
    order, rows = _sig_rows(c["ind"], c["w"])
    tab = U.table(["Asset", "MoM", "Trend", "Ziel"], rows, "lrrr")
    disc = L + ["", f"Signale (1x-Kurse, Stand {U.de_short(c['asof'])}):", "```"] + tab + ["```",
                "MoM = Ø der Ranglisten " + " & ".join("/".join(map(str, m)) for m in RANKINGS.values()) + " M", f"Trend = Ø SMA{SMA_SHORT}/SMA{SMA_LONG[0]}–{SMA_LONG[-1]}"]
    ntfy = L + ["", f"Signale (Stand {U.de_short(c['asof'])}):"] + [
        f"{r[0]}: MoM {r[1]}, Trend {r[2]}, Ziel {r[3]}" for r in rows]
    tail = []
    if c["stale"]:
        tail += ["", "⚠️ Kursdaten evtl. veraltet — Retry läuft; ntfy erst mit frischen Daten."]
    if c["warns"]:
        tail += ["", "⚠️ Datenprüfung:"] + [f"• {w}" for w in c["warns"][:6]]
    if c["no_new_day"]:
        tail += [f"ℹ️ Kein neuer US-Handelstag seit {U.de_short(c['asof'])} (Wochenende/Feiertag)"]
    tail += ["", INFO_FOOTER]
    disc = [x for x in disc if x is not None] + tail
    ntfy = [x for x in ntfy if x is not None] + tail
    return "\n".join(ntfy).replace("\n\n\n", "\n\n"), "\n".join(disc).replace("\n\n\n", "\n\n")


# ==========================================================================
#  Hauptfunktion
# ==========================================================================
def run_strategy(raw=None, write_files=True):
    if raw is None:
        try:
            raw = load_data()
        except Exception as e:
            mark_error(e)
            return ("Error", None, f"{STRAT_NAME}: Daten konnten nicht geladen werden: {e}" + "\n" + U.ERROR_HINT)
    grid, P, RET, stale, warns, fr = prepare(raw)
    btc = btc_series(raw)
    rows, W, sc, WF, det, binfo = compute(P, RET, btc=btc)
    idx = P.index
    i_last = len(idx) - 1
    k = len(rows) - 1                                        # juengste Monatsentscheidung
    dec = idx[rows[k]].date()
    trade = U.next_session_after(dec)
    bk = binfo[k] or {}                                      # Bitcoin-Kurs der juengsten Entscheidung
    btc_final = bool(bk.get("final", True))
    btc_target = trade - pd.Timedelta(days=1)                # Tagesschluss, der fuer den Handel am `trade` zaehlt
    w, w_prev = WF[k], (WF[k - 1] if k > 0 else np.zeros(len(AL)))
    nd = [d for d in U.nyse_sessions(trade, trade + pd.Timedelta(days=45)) if (d.month, d.year) != (trade.month, trade.year)]
    next_trade = nd[0] if nd else None
    next_dec = max(d for d in U.nyse_sessions(trade, next_trade) if d < next_trade) if next_trade else None

    # ---- ntfy: genau einmal je Monatsentscheidung, am/ab dem Handelstag ----
    # Fehlt der Schlusskurs des juengsten Monatsletzten noch (veraltete Daten), ist das neue Monatssignal ausstehend
    me = U.last_month_end_session(U.expected_session_date())
    pend_dec = me if (me is not None and me > dec) else None
    pend_trade = U.next_session_after(pend_dec) if pend_dec else None
    # Entschieden und gerechnet wird nach dem US-Kalender (trade = US-Handelstag, Bitcoin-Schluss davor). Gemeldet wird am
    # Handelstag im wikifolio: ist am US-Handelstag in Deutschland kein Handel (Xetra zu), am naechsten Xetra-Tag.
    wf = U.wf_trade_day(trade)
    today = U.berlin_today()
    state = U.load_json(NOTIFY_FILE)
    signal, late = None, False
    if state.get("lastDecision") != dec.isoformat():
        if today > wf + pd.Timedelta(days=NTFY_LATE_DAYS):
            state["lastDecision"] = dec.isoformat(); state["skipped"] = today.isoformat()   # Erststart mitten im Monat
            if write_files:
                U.save_json(NOTIFY_FILE, state)
        elif today >= wf and not stale and btc_final and U.is_wf_day(today):   # am Handelstag im wikifolio, Bitcoin-Schluss da
            signal = _change_type(w, w_prev)
            if signal == "HOLD" and not _delta_lines(w, w_prev):
                signal = "NOCHANGE"
            late = today > wf
            state.update(lastDecision=dec.isoformat(), sentOn=today.isoformat(), signal=signal)
            PENDING_STATE.clear(); PENDING_STATE.update(state)       # wird erst nach erfolgreichem Push gespeichert
    # Ersatzreihe (z. B. ^NDX statt QQQ): Meldung geht trotzdem raus, der Bot rechnet stuendlich nach (refreshLater).
    # Ist die echte Reihe wieder da und ergibt ein anderes Ziel als gemeldet -> genau eine KORREKTUR-Meldung.
    fb_now = sorted(a for a in AL if SIG_SOURCE.get(a, {}).get("fallback"))
    w_sent = None
    if signal is not None:
        state.update(fallback=fb_now, weights=[round(float(x), 6) for x in w])
        PENDING_STATE.clear(); PENDING_STATE.update(state)
    elif (state.get("lastDecision") == dec.isoformat() and state.get("fallback") and not fb_now and not stale
          and btc_final and today >= wf and len(state.get("weights") or []) == len(AL)):
        ws = np.array(state["weights"], float)
        if _delta_lines(w, ws) and U.is_wf_day(today):
            signal, w_sent = "CORRECTION", ws
            state.update(fallback=[], weights=[round(float(x), 6) for x in w], corrected=today.isoformat())
            PENDING_STATE.clear(); PENDING_STATE.update(state)
        elif not _delta_lines(w, ws):
            state["fallback"] = []                                   # echte Reihe bestaetigt die Meldung
            if write_files:
                U.save_json(NOTIFY_FILE, state)

    P_live, _ = btc_override(P, i_last, btc)                 # Anzeige „heute“: Bitcoin wie bei einer Entscheidung heute
    ind = live_indicators(P_live, i_last)
    Rv = RET.values
    vol_pre = MC.port_vols(Rv, rows[k], W[k], VT_WINDOWS)          # Signal-Portfolio vor VT, Stand Entscheidung
    vol_now = MC.port_vols(Rv, i_last, w, VT_WINDOWS)              # gehaltenes Ziel-Portfolio (nach VT), Stand heute
    vol_asset = {a: U.num(float(np.nan_to_num(Rv[i_last - 62:i_last + 1, AL.index(a)]).std() * np.sqrt(252)), 4) for a in AL}
    ctx = dict(signal=signal, late=late, today=today, dec=dec, trade=wf, trade_us=trade, w=w, w_prev=w_prev, pend_dec=pend_dec, pend_trade=U.wf_trade_day(pend_trade), vt=sc[k], next_dec=next_dec,
               btc_date=bk.get("date"), btc_final=btc_final, btc_target=btc_target, btc_fallback=bool(bk.get("fallback")),
               vol_pre=vol_pre, vol_now=vol_now,
               next_trade=U.wf_trade_day(next_trade), ind=ind, asof=idx[-1].date(), stale=stale, warns=warns, w_sent=w_sent,
               fb=[(ASSETS[a]["short"], SIG_SOURCE[a]["ticker"], ASSETS[a]["signal"]) for a in fb_now],
               no_new_day=(not stale) and idx[-1].date() < U.berlin_yesterday())
    ntfy_text, disc_text = build_messages(ctx)

    # ---- History / Status (Dashboard) ----
    hist = []
    for j in range(len(rows)):
        dj = idx[rows[j]].date()
        p1 = det["P1"][j]
        lead = AL[int(np.argmax(p1))] if p1.max() > 0 else "CASH"
        hist.append(dict(date=dj.isoformat(), trade=(U.next_session_after(dj).isoformat() if j == len(rows) - 1 else idx[min(rows[j] + 1, len(idx) - 1)].date().isoformat()),
                         allocation=MC.signature(AL, WF[j], eps=U.W_EPS), lead=lead, vt=round(float(sc[j]), 4)))
    order, trows = _sig_rows(ind, w)
    status = {
        "strategy": STRAT_LONG, "name": STRAT_NAME, "key": STRAT_KEY,
        "updated": pd.Timestamp.now(tz=U.TZ).isoformat(),
        "rebalance": "monthly", "rebalanceLabel": "Signal Monatsletzter → Handel 1. Handelstag",
        "asOf": idx[-1].date().isoformat(), "needsRetry": bool(stale), "dataWarnings": warns + [f"Yahoo: {n}" for n in YC.NOTES],
        "refreshLater": bool(fb_now),       # Ersatzreihe aktiv -> Dashboard-Zeitgeber startet stuendlich neu (echte Reihe holen)
        "signalSources": {a: {"ticker": SIG_SOURCE.get(a, {}).get("ticker", ASSETS[a]["signal"]),
                              "fallback": bool(SIG_SOURCE.get(a, {}).get("fallback", False)),
                              "reason": SIG_SOURCE.get(a, {}).get("reason", ""),
                              "switch": SIGNAL_SWITCH if ASSETS[a].get("signal_old") else None,
                              "before": ASSETS[a].get("signal_old")} for a in AL},
        "decisionDate": dec.isoformat(), "tradeDate": trade.isoformat(),
        # Schlusskurse der Entscheidung: Nasdaq/UST/Gold am NYSE-Tag decisionDate; Bitcoin am juengsten abgeschlossenen
        # UTC-Tag vor dem Handel (btcTarget = Vortag des Handels). btcFinal = false -> Signal vorlaeufig, keine ntfy.
        "btcDate": bk["date"].isoformat() if bk.get("date") else None, "btcTarget": btc_target.isoformat(), "btcFinal": btc_final, "btcFallback": bool(bk.get("fallback")),
        "nextDecision": next_dec.isoformat() if next_dec else None,
        "nextRebalance": next_trade.isoformat() if next_trade else None,
        "changedToday": bool(signal in ("BUY", "SELL", "SWITCH", "HOLD")), "changeType": signal,
        "monthlyNotifyToday": bool(signal is not None), "late": bool(late), "pendingDecision": pend_dec.isoformat() if pend_dec else None,
        "pendingTrade": pend_trade.isoformat() if pend_trade else None,
        "vtFactor": round(float(sc[k]), 4), "cooldown": 0,
        "weightDecimals": 1,
        "vola": {"cap": VT_TARGET, "windows": list(VT_WINDOWS),
                 "signalPre": [U.num(v, 4) for v in vol_pre], "signalPreMean": U.num(float(np.mean(vol_pre)), 4),
                 "factor": round(float(sc[k]), 4), "decisionDate": dec.isoformat(),
                 "holdingNow": [U.num(v, 4) for v in vol_now], "holdingNowMean": U.num(float(np.mean(vol_now)), 4),
                 "asOf": idx[-1].date().isoformat(), "assetVol63": vol_asset},
        "allocation": ([{"asset": a, "display": ASSETS[a]["display"], "weight": round(float(w[AL.index(a)]), 4),
                         "leverage": ASSETS[a]["leverage"], "product": ASSETS[a]["product"], "isin": ASSETS[a]["isin"]}
                        for a in sorted(AL, key=lambda a: -w[AL.index(a)]) if w[AL.index(a)] > U.W_EPS]
                       or [{"asset": "CASH", "display": "Cash", "weight": 1.0, "leverage": 1, "product": "—", "isin": ""}]),
        "signals": {a: {"display": ASSETS[a]["display"], "leverage": ASSETS[a]["leverage"],
                        "momentum": U.num(ind[a]["mom"]), "momA": U.num(ind[a]["mom_a"]), "momB": U.num(ind[a]["mom_b"]),
                        "trend": U.num(ind[a]["trend"]), "target": U.num(w[AL.index(a)], 4)} for a in AL},
        "table": {"head": ["Baustein", "Ø-MoM", "Trend", "Vola", "Ziel"],
                  "note": (f"Ø-MoM = Mittel der Ranglisten MoM {' M und '.join('/'.join(map(str, m)) for m in RANKINGS.values())} M · Trend = Ø über L={SMA_LONG[0]}–{SMA_LONG[-1]} "
                           f"von SMA{SMA_SHORT}/SMA_L − 1 · Vola = 63 Tage, annualisiert, gehebelt · Ziel = Zielquote nach Vol-Target"),
                  "rows": [[f"{ASSETS[a]['leverage']}x {ASSETS[a]['short']}", U.num(ind[a]["mom"]), U.num(ind[a]["trend"]),
                            vol_asset[a], U.num(w[AL.index(a)], 4)] for a in order],
                  "kinds": ["text", "spct", "spct", "pct1", "pct1"]},
        "timeline": {"span": "letzte 120 Monatsentscheidungen",
                     "what": "welches Asset auf Platz 1 lag (höchstes Momentum; Anteil über alle 202 Teilentscheidungen)",
                     "items": [{"date": h["date"], "lead": h["lead"], "allocation": h["allocation"]} for h in hist[-120:]]},
        "freshness": fr, "firstDates": U.merge_first(U.load_json(STATUS_FILE).get("firstDates"), {t: U.first_date(s) for t, s in raw.items()}),
    }
    if write_files:
        U.save_json(STATUS_FILE, status)
        try:
            with open(HISTORY_FILE, "w", encoding="utf-8") as f:
                f.write("decision_date,trade_date,allocation,vt_factor,platz1\n")
                for h in hist:
                    f.write(f"{h['date']},{h['trade']},{h['allocation']},{h['vt']},{h['lead']}\n")
        except Exception as e:
            print(f"History-Schreibfehler (ignoriert): {e}")
    return signal, ntfy_text, disc_text
