# ============================================================================
#  levGTAA — Momentum-GTAA (freigegeben 29.09.2026, Stand Backtest-Runde 16; Anleihe ab 17.10.2026: 3x IEF statt 5x TLT)
#  Single Source of Truth fuer alle Parameter und Anzeigen.
#
#  Korb: Nasdaq 100, Bitcoin, US-Staatsanleihen, Gold — kein WTI.
#  Invest-Hebel (Produkt): 3x Nasdaq 100, 1x Bitcoin, 3x US-Treasury 7-10y (IEF), 3x Gold.
#  Signale IMMER auf 1x-Kursen (QQQ ab 12/2026, davor ^NDX; BTC-USD, TLT, GC=F). Das Anleihe-Signal bleibt TLT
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
#     zulaessig, wenn MoM > 0 UND SMA35 > SMA_L
#     Platz 1 = 40 %, Platz 2 = 60 %; nur ein Asset zulaessig -> 50 %; Rest Cash
#     Mittel ueber alle L;  Endgewicht = 1/2 * (a) + 1/2 * (b)
#     (a) MoM 1/3/6/12 Monate, (b) MoM 3/6/12 Monate (je Mittel der Monatsrenditen)
#  Gilt ab PARAM_SWITCH = 31.10.2026, dem Tag nach der letzten Monatsentscheidung mit den alten Werten: die erste echte
#  Entscheidung mit den neuen Parametern ist der Monatsschluss 30.11.2026, und schon die taeglichen Vorschauen im November
#  ("heute simuliert" = naechste Monatsentscheidung) rechnen damit. Die gehaltene Entscheidung vom 30.10. und alle frueheren
#  rechnen mit OLD_PARAMS (1/3/6/9 + 3/6/12, SMA30; L 125..225 wie neu),
#  damit die Umstellung keine Umschichtung mitten im Monat ausloest.
#  Festlegung 29.11.2026 (unabhaengige Neuberechnung, studien/STUDIE.md im Dashboard-Repo, Abschnitt "Festlegung 29.11.2026"):
#  eine Regel fuer alle Strategien: Bereichsmittel der Nachbarschaft, Plateau = alle Werte innerhalb 0,01 Sharpe vom
#  besten, gewaehlt wird die Plateau-Mitte (Abstand zu den Klippen). Bewertet OHNE Bitcoin 1988-2026, weil der scheinbare
#  Vorteil langer kurzer SMAs (75-100) nur aus wenigen Bitcoin-Zyklen ab 2015 stammt (ohne BTC im selben Zeitraum nicht).
#  Plateau SMA kurz 20-55, Mitte 37,5; 35 und 40 gleichauf, 40 mit besserer schwaechster Marktphase -> damals SMA40 (s. u.).
#  Mit Bitcoin ist 40 nicht schlechter (+0,008 Sharpe ggue. 50, SE 0,010). 1/3/6/12 + 3/6/12 bei allen 9 SMA-Laengen vor
#  1/3/6/9. Band 125-225 und Vol-Target 55 % im flachen Bereich. Kuenftige Aenderungen muessen statistisch besser sein.
#  Endgueltig 30.11.2026: SMA35. Gleichmaessiges Raster 20-100 (5er), zwei unabhaengige Rechnungen, ohne Bitcoin:
#  Leistung 30/35/40/45/50 gleichauf (alle |z| < 1,4 gegen 40; 35 vs 40 Sharpe-Differenz <= 0,002, Haelften kippen);
#  Robustheit (Anteil von 2.000 Bootstrap-Ziehungen im Plateau): S30 56 %, S35 61 %, S40 57,5 %, S45 51 %, S50 42 %;
#  S35 gegen S40 +3,5 Pp. (z 6,9, in zwei Teillaeufen +3,8/+3,2). Leistung gleichauf -> Robustheit entscheidet -> SMA35.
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
    "NASDAQ100": dict(signal="QQQ", signal_old="^NDX", ret="QQQ", leverage=3, display="Nasdaq 100", short="Nasdaq",
                      product="WisdomTree NASDAQ 100 3x Daily Leveraged", isin="IE00BLRPRL42"),
    "BTC":       dict(signal="BTC-USD", ret="BTC-USD", leverage=1, display="Bitcoin", short="Bitcoin",
                      product="iShares Bitcoin ETP", isin="XS2940466316", crypto=True),
    "UST_IEF":   dict(signal="TLT", ret="IEF", leverage=3, display="US-Treasury 7-10y", short="UST",
                      product="WisdomTree US Treasuries 10Y 3x Daily Leveraged", isin="IE00BKT09032"),
    "GOLD":      dict(signal="GC=F", ret="GLD", leverage=3, display="Gold", short="Gold",
                      product="WisdomTree Gold 3x Daily Leveraged", isin="IE00B8HGT870"),
}

RANKINGS = {"MoM 1/3/6/12": (1, 3, 6, 12), "MoM 3/6/12": (3, 6, 12)}
SMA_SHORT = 35                          # ab Monatsentscheidung 30.11.2026 (endgueltig 30.11.2026)
SMA_LONG = list(range(125, 226))        # 125..225, 1er-Schritte (101 Laengen), unveraendert
PARAM_SWITCH = "2026-10-31"             # ab diesem Tag die Parameter oben (erste Monatsentscheidung 30.11.2026), davor OLD_PARAMS
# Nasdaq-Signal mit Dividenden (Total Return): ab SIGNAL_SWITCH QQQ (dividendenbereinigt wie TLT, damit der Momentum-Vergleich fair ist),
# davor ^NDX (reiner Kursindex, startete im Momentum-Vergleich um die Dividende ~0,6 % p. a. benachteiligt).
# Erste Entscheidung mit QQQ: Monatsschluss 31.12.2026; alle frueheren Entscheidungen bleiben unveraendert (^NDX).
# Rueckfallebene (common.pick_signal): QQQ fehlt/veraltet/abgeschnitten/unplausibel zu ^NDX -> heute ^NDX (Ersatz, gemeldet).
# Backtest 1987-12/2026 (STUDIE.md im Dashboard-Repo): Sortino 1,191 vs. 1,177, Bootstrap P(besser) 92 %, 15 von 21 Tranchen.
SIGNAL_SWITCH = "2026-12-01"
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
