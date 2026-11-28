# ============================================================================
#  levGTAA — Momentum-GTAA (freigegeben 29.09.2026, Stand Backtest-Runde 16; Anleihe ab 17.10.2026: 3x IEF statt 5x TLT)
#  Single Source of Truth fuer alle Parameter und Anzeigen.
#
#  Korb: Nasdaq 100, Bitcoin, US-Staatsanleihen, Gold — kein WTI.
#  Invest-Hebel (Produkt): 3x Nasdaq 100, 1x Bitcoin, 3x US-Treasury 7-10y (IEF), 3x Gold.
#  Signale IMMER auf 1x-Kursen (wie im Backtest: ^NDX, BTC-USD, TLT, GC=F). Das Anleihe-Signal bleibt TLT
#  (Runde 33: Signal TLT und Signal IEF bei 3x IEF statistisch gleichwertig, Bootstrap P 0,33; TLT = freigegebenes
#  Signal, auf dem alle Parameter bestimmt wurden). Vola fuer das Vol-Target aus IEF x 3 (= gehandeltes Produkt).
#
#  Zeitplan: Signal = Schlusskurse des LETZTEN Handelstags des Monats,
#            Handel  = 1. Handelstag des Folgemonats (NYSE-Kalender).
#            Bitcoin (ab 31.10.2026): juengster abgeschlossener Tagesschluss (UTC) vor dem Handelstag, z. B. Sonntag bei
#            Handel am Montag; nur der Wert der Entscheidungszeile wird ersetzt, die Historie bleibt auf NYSE-Tagen.
#            Backtest dazu (studien/STUDIE.md im Dashboard-Repo, 10/2014-10/2026): 5 von 70 Entscheidungen anders,
#            CAGR -0,2 % p. a. (nicht signifikant); gewaehlt, damit die juengste Information zaehlt.
#
#  Regel (je Rangliste a/b und je L = 125..225 in 1er-Schritten):
#     zulaessig, wenn MoM > 0 UND SMA50 > SMA_L
#     Platz 1 = 40 %, Platz 2 = 60 %; nur ein Asset zulaessig -> 50 %; Rest Cash
#     Mittel ueber alle L;  Endgewicht = 1/2 * (a) + 1/2 * (b)
#     (a) MoM 1/3/6/12 Monate, (b) MoM 3/6/12 Monate (je Mittel der Monatsrenditen)
#  Gilt ab PARAM_SWITCH = 31.10.2026, dem Tag nach der letzten Monatsentscheidung mit den alten Werten: die erste echte
#  Entscheidung mit den neuen Parametern ist der Monatsschluss 30.11.2026, und schon die taeglichen Vorschauen im November
#  ("heute simuliert" = naechste Monatsentscheidung) rechnen damit. Die gehaltene Entscheidung vom 30.10. und alle frueheren
#  rechnen mit OLD_PARAMS (1/3/6/9 + 3/6/12, SMA30; L 125..225 wie neu),
#  damit die Umstellung keine Umschichtung mitten im Monat ausloest.
#  Begruendung (studien/STUDIE.md im Dashboard-Repo, Nachtrag 28.11.2026; Mittel ueber alle 21 Entscheidungstage):
#  Raster SMA kurz 20-140 x Band-Mitte 150-250 x 4 Ranglisten, bewertet mit fuenf robusten Kennzahlen (Sharpe, Ø MaxDD
#  ueber die 21 Entscheidungstage, MaxDD, schlechtester Teilzeitraum, Minimax-Regret). SMA50 mit Band 125-225 erfuellt
#  3 von 5, das alte SMA30 keine; gegen 1/3/6/9 + SMA30: Sharpe 0,791 statt 0,783, MaxDD -52,9 statt -55,4 %, Ø MaxDD
#  -55,5 statt -56,6 %, schlechtester Teilzeitraum 14,1 statt 13,7 %. Band 150-250 nur +0,008 Sharpe, aber bei allen
#  drei Risikokennzahlen schlechter -> Band bleibt 125-225. 1/3/6/12 + 3/6/12 in jeder Rasterzelle vor 1/3/6/9.
#  Vol-Target 55 %: Mitte des flachen Bereichs 40-70 %.
#  Vol-Target 55 %: Faktor = Mittel ueber 42/63/84 Tage von min(1, 0.55 / Vola des
#     gehebelten Portfolios); Zielgewicht = Gewicht * Faktor, Rest Cash.
#
#  Backtest 1993+ mit 3x IEF / Signal TLT (21 Tranchen, korrigierte Daten): CAGR 31,9 %, MaxDD -43 %,
#     Sortino 1,23, z31 3,30, z4 3,73, P(DD<-50 %) 6 %, P(DD<-75 %) 0 %; BTC ohne Drift 27,0 % / Sortino 1,09.
#  Nur letzter Handelstag: CAGR 35,1 %, MaxDD -47 %, Sortino 1,33, z31 3,39, z4 4,06, P(DD<-50 %) 7 %.
#  Zum Vergleich 5x TLT 1993+: CAGR 34,6 %, MaxDD -48 %, Sortino 1,26, P(DD<-50 %) 17 %.
#  (Langhistorie 1987+ nur mit 5x TLT rechenbar: CAGR 28,1 %, MaxDD -62 %, Sortino 1,05.)   KEINE ANLAGEBERATUNG.
# ============================================================================
STRAT_NAME = "levGTAA"
STRAT_LONG = "levGTAA (Momentum, monatlich)"
STRAT_ASCII = "levGTAA"                 # ntfy-Titel (Header muessen ASCII sein)
STRAT_KEY = "levgtaa"

# Reihenfolge = Spaltenreihenfolge im Backtest (bestimmt Gleichstands-Regel)
ASSETS = {
    "NASDAQ100": dict(signal="^NDX", ret="QQQ", leverage=3, display="Nasdaq 100", short="Nasdaq",
                      product="WisdomTree NASDAQ 100 3x Daily Leveraged", isin="IE00BLRPRL42"),
    "BTC":       dict(signal="BTC-USD", ret="BTC-USD", leverage=1, display="Bitcoin", short="Bitcoin",
                      product="iShares Bitcoin ETP", isin="XS2940466316", crypto=True),
    "UST_IEF":   dict(signal="TLT", ret="IEF", leverage=3, display="US-Treasury 7-10y", short="UST",
                      product="WisdomTree US Treasuries 10Y 3x Daily Leveraged", isin="IE00BKT09032"),
    "GOLD":      dict(signal="GC=F", ret="GLD", leverage=3, display="Gold", short="Gold",
                      product="WisdomTree Gold 3x Daily Leveraged", isin="IE00B8HGT870"),
}

RANKINGS = {"MoM 1/3/6/12": (1, 3, 6, 12), "MoM 3/6/12": (3, 6, 12)}
SMA_SHORT = 50
SMA_LONG = list(range(125, 226))        # 125..225, 1er-Schritte (101 Laengen), unveraendert
PARAM_SWITCH = "2026-10-31"             # ab diesem Tag die Parameter oben (erste Monatsentscheidung 30.11.2026), davor OLD_PARAMS
OLD_PARAMS = ({"MoM 1/3/6/9": (1, 3, 6, 9), "MoM 3/6/12": (3, 6, 12)}, list(range(125, 226)), 30)   # (Ranglisten, SMA_LONG, SMA_SHORT)
TILT = (0.40, 0.60)                     # Platz 1, Platz 2
SLOTFLOOR = 0.50                        # nur ein Asset zulaessig -> max(40 %, 50 %)
VT_TARGET = 0.55
VT_WINDOWS = (42, 63, 84)

GRID_START = "1999-01-04"               # US-Gitter (Warmup); History ab HISTORY_START
HISTORY_START = "2003-08-01"               # ab hier vollständige TLT/IEF-Historie (Yahoo ab 30.07.2002 + 12M-Momentum)
TRY_COUNT = 3

NTFY_LATE_DAYS = 7                      # verspaetete Monatsmeldung max. 7 Kalendertage nach dem Handelstag
INFO_FOOTER = "Hebel-ETPs: Pfad-/Emittentenrisiko. KEINE ANLAGEBERATUNG."

# Datenpruefung: Mindestanzahl Kurse je Signalreihe (Strategie braucht SMA/Momentum-Fenster + Reserve). Beginnt eine Reihe
# spaeter als beim letzten Lauf (abgeschnittene Yahoo-Antwort), wird ebenfalls nicht entschieden (Retry).
MIN_ROWS = 600
