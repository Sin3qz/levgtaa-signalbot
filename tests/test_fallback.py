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
"""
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
    print("\nRueckfallebenen:", "alles in Ordnung" if not BAD else f"{len(BAD)} Fehler")
    sys.exit(1 if BAD else 0)


if __name__ == "__main__":
    main()
