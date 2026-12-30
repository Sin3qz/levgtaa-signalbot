"""Rueckfallebenen der Signalreihe QQQ (Total Return) <-> ^NDX (Kursindex), auf echten Yahoo-Kursen mit gezielt
beschaedigten Kopien. Aufruf aus dem Repo-Ordner: python3 tests/test_fallback.py  (Exit 1 bei Fehler)

Geprueft:
  A  normal: QQQ wird genutzt, kein Ersatz, Entscheidungen vor SIGNAL_SWITCH identisch mit reinem ^NDX
  B  QQQ nicht geladen            -> heute ^NDX (Ersatz gemeldet), Entscheidung moeglich
  C  QQQ ohne juengsten Kurs      -> Ersatz ^NDX
  D  QQQ juengster Kurs falsch    -> Abweichung zum Index -> Ersatz ^NDX
  E  QQQ-Bereinigung kaputt       -> 12-Monats-Abweichung -> Ersatz ^NDX
  F  QQQ abgeschnitten (kurz)     -> Ersatz ^NDX
  G  ^NDX nicht geladen           -> QQQ heute, Historie vor dem Stichtag mit QQQ (gemeldet), kein Abbruch
  H  beide veraltet               -> keine Entscheidung (needsRetry), wie bisher
  I  beide nicht ladbar           -> load_data bricht ab
  J  Dividendenbereinigung (Pruefabruf unbereinigt + adjclose + Ausschuettung) auf echten Daten: in Ordnung
  K  jüngste Ausschuettung von Yahoo nicht eingerechnet -> Ersatz ^NDX (der Index-Abgleich allein merkt das nicht)
  L  Bereinigungsfaktor springt ohne Ausschuettung        -> Ersatz ^NDX
  M  Pruefabruf fehlgeschlagen                            -> QQQ bleibt, Hinweis
  N  Monatsmeldung mit Ersatz, echte Reihe wieder da: anderes Ziel -> KORREKTUR, gleiches Ziel -> keine Meldung;
     Status refreshLater solange Ersatz aktiv
"""
import json
import shutil
import tempfile
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.getcwd())
from strategies import runner as R          # noqa: E402
from strategies.constants import SIGNAL_SWITCH  # noqa: E402

BAD = []


def check(label, ok, detail=""):
    print(("OK     " if ok else "FEHLER ") + label + (f"  ({detail})" if detail else ""))
    if not ok:
        BAD.append(label)


def run(raw):
    grid, P, RET, stale, warns, fr = R.prepare(raw)
    rows, W, sc, WF, det, info = R.compute(P, RET)
    return dict(P=P, stale=stale, warns=warns, src=dict(R.SIG_SOURCE), rows=rows, W=W, WF=WF, idx=P.index)


def main():
    raw0 = R.load_data()
    base = run(dict(raw0))
    nq = base["src"]["NASDAQ100"]
    check("A: QQQ genutzt, kein Ersatz", nq["ticker"] == "QQQ" and not nq["fallback"], str(nq))
    check("A: keine ERSATZ-Warnung", not any(w.startswith("ERSATZ") for w in base["warns"]), "; ".join(base["warns"][:3]))
    # Signalgewichte vor dem Stichtag = reine ^NDX-Rechnung (vor Vol-Target; das Vol-Target rechnet wie bisher mit QQQ)
    rawn = dict(raw0); rawn["QQQ"] = raw0["^NDX"]
    ref = run(rawn)
    old = base["idx"][base["rows"]] < pd.Timestamp(SIGNAL_SWITCH)
    same = np.allclose(base["W"][old], ref["W"][old], atol=1e-12)
    check(f"A: {old.sum()} Entscheidungen vor {SIGNAL_SWITCH} unveraendert (^NDX)", same)

    def fb(label, raw, expect="^NDX"):
        r = run(raw)
        s = r["src"]["NASDAQ100"]
        ok = s["ticker"] == expect and (s["fallback"] == (expect == "^NDX")) and not r["stale"]
        check(label, ok, f"{s['ticker']}, Ersatz={s['fallback']}, needsRetry={r['stale']}; " + "; ".join(r["warns"][:2])[:220])
        return r

    raw = dict(raw0); raw["QQQ"] = None
    r = fb("B: QQQ nicht geladen -> ^NDX", raw)
    check("B: Ersatz steht in den Warnungen", any(w.startswith("ERSATZ") for w in r["warns"]))
    raw = dict(raw0); raw["QQQ"] = raw0["QQQ"].iloc[:-1]
    fb("C: QQQ ohne juengsten Kurs -> ^NDX", raw)
    raw = dict(raw0); q = raw0["QQQ"].copy(); q.iloc[-1] *= 1.06; raw["QQQ"] = q
    fb("D: QQQ juengster Kurs +6 % falsch -> ^NDX", raw)
    raw = dict(raw0); q = raw0["QQQ"].copy(); q.iloc[: len(q) - 120] *= 0.92; raw["QQQ"] = q
    fb("E: QQQ-Bereinigung kaputt (Sprung -8 % vor 120 Tagen) -> ^NDX", raw)
    raw = dict(raw0); raw["QQQ"] = raw0["QQQ"].iloc[-300:]
    fb("F: QQQ abgeschnitten (300 Kurse) -> ^NDX", raw)
    raw = dict(raw0); raw["^NDX"] = None
    r = fb("G: ^NDX nicht geladen -> QQQ", raw, expect="QQQ")
    check("G: Hinweis auf Historie mit QQQ", any("nicht geladen" in w for w in r["warns"]), "; ".join(r["warns"][:2])[:200])
    raw = dict(raw0); raw["QQQ"] = raw0["QQQ"].iloc[:-1]; raw["^NDX"] = raw0["^NDX"].iloc[:-1]
    r = run(raw)
    check("H: beide veraltet -> needsRetry", bool(r["stale"]), "; ".join(r["warns"][:2])[:200])

    def failing(t, n):
        if t in ("QQQ", "^NDX"):
            raise RuntimeError("Test: nicht ladbar")
        return raw0[t]
    try:
        R.load_data(fetch=failing)
        check("I: beide nicht ladbar -> Abbruch", False, "kein Fehler ausgeloest")
    except RuntimeError as e:
        check("I: beide nicht ladbar -> Abbruch", "Weder" in str(e), str(e))
    # ---- Dividendenbereinigung ----
    from strategies import common as U
    adj0 = (raw0.adj or {}).get("QQQ")
    ok, w = U.adj_check("Nasdaq (QQQ)", adj0, raw0["QQQ"])
    check("J: Dividendenbereinigung QQQ in Ordnung", ok and adj0 is not None, "; ".join(w)[:200])

    def with_adj(raw, frame):
        rr = R.Raw(raw); rr.adj = {"QQQ": frame}
        return rr
    ex = adj0.index[adj0["div"] > 0][-1]
    f = adj0["adjclose"] / adj0["close"]
    k = (f.loc[ex] / f.shift(1).loc[ex])                           # Schritt der juengsten Ausschuettung
    fr2 = adj0.copy(); fr2.loc[fr2.index < ex, "adjclose"] *= k   # Yahoo hat sie (noch) nicht eingerechnet
    q = raw0["QQQ"].copy(); q.loc[q.index < ex] *= k
    rg = run(dict(raw0, QQQ=q))
    check(f"K: Index-Abgleich allein erkennt fehlende Ausschuettung {ex.date()} nicht", rg["src"]["NASDAQ100"]["ticker"] == "QQQ")
    r = fb(f"K: Ausschuettung {ex.date()} nicht eingerechnet -> ^NDX", with_adj(dict(raw0, QQQ=q), fr2))
    check("K: Grund nennt die Bereinigung", "Dividendenbereinigung" in r["src"]["NASDAQ100"]["reason"], r["src"]["NASDAQ100"]["reason"][:160])
    d0 = adj0.index[-40]
    fr3 = adj0.copy(); fr3.loc[fr3.index < d0, "adjclose"] *= 0.99
    q3 = raw0["QQQ"].copy(); q3.loc[q3.index < d0] *= 0.99
    fb("L: Bereinigungsfaktor springt ohne Ausschuettung -> ^NDX", with_adj(dict(raw0, QQQ=q3), fr3))
    r = fb("M: Pruefabruf fehlgeschlagen -> QQQ bleibt", with_adj(dict(raw0), None), expect="QQQ")
    check("M: Hinweis 'nicht prüfbar'", any("nicht prüfbar" in x for x in r["warns"]), "; ".join(r["warns"][:2])[:160])

    # ---- Korrektur-Meldung (in einer Kopie des Repos, ohne ntfy) ----
    cwd = os.getcwd(); tmp = tempfile.mkdtemp()
    try:
        for fn in os.listdir(cwd):
            if fn.endswith(".json") or fn.endswith(".csv"):
                shutil.copy(os.path.join(cwd, fn), tmp)
        os.chdir(tmp)
        rawq = dict(raw0); rawq["QQQ"] = None                       # Ersatz aktiv
        R.run_strategy(raw=rawq, write_files=True)
        st = json.load(open(R.STATUS_FILE, encoding="utf-8"))
        check("N: Status refreshLater bei Ersatz", st.get("refreshLater") is True)
        sig, ntfy, _ = R.run_strategy(raw=dict(raw0), write_files=True)
        st = json.load(open(R.STATUS_FILE, encoding="utf-8"))
        check("N: Status ohne Ersatz: refreshLater aus", st.get("refreshLater") is False and sig is None, str(sig))
        dec = st["decisionDate"]
        wt = {x["asset"]: float(x["weight"]) for x in st["allocation"]}
        cur = [wt.get(a, 0.0) for a in R.AL]
        other = list(cur); other[0] = 0.4 if cur[0] < 0.2 else 0.0          # sicher anderes Ziel als heute
        for lab, sent, expect in (("anderes Ziel -> KORREKTUR", other, "CORRECTION"),
                                  ("gleiches Ziel -> keine Meldung", cur, None)):
            json.dump({"lastDecision": dec, "signal": "HOLD", "fallback": ["NASDAQ100"], "weights": sent},
                      open(R.NOTIFY_FILE, "w", encoding="utf-8"))
            R.PENDING_STATE.clear()
            if expect and not U.ntfy_allowed(U.berlin_today()):
                print("--     N: heute kein Handelstag – Korrektur-Test uebersprungen"); continue
            sig, ntfy, _ = R.run_strategy(raw=dict(raw0), write_files=True)
            ok = sig == expect and (expect is None or "KORREKTUR" in (ntfy or ""))
            check(f"N: Meldung mit Ersatz, echte Reihe: {lab}", ok, f"Signal {sig}")
            if expect:
                check("N: Korrektur wird gemerkt (keine zweite)", R.PENDING_STATE.get("fallback") == [])
            else:
                check("N: Ersatz-Kennzeichen geloescht", json.load(open(R.NOTIFY_FILE)).get("fallback") == [])
    finally:
        os.chdir(cwd); shutil.rmtree(tmp, ignore_errors=True)

    print("\nRueckfallebenen:", "alles in Ordnung" if not BAD else f"{len(BAD)} Fehler")
    sys.exit(1 if BAD else 0)


if __name__ == "__main__":
    main()
