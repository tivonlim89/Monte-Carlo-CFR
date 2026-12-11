# Bazaar – Regelanalyse und Entscheidungstabellen (Runde 1)

Dieses Dokument ist die Vorlage für einen Bazaar-Bot. Alle Schwellen, Frequenzen und Größen
stehen in [`params.json`](params.json) und lassen sich dort ändern, ohne den Code anzufassen.
Die Equity-Zahlen kommen aus [`build_tables.py`](build_tables.py) (Monte Carlo, liegen in
[`tables/`](tables/)).

---

## 1. Was ist anders als bei normalem Hold'em?

| Punkt | Regel | Was es strategisch bedeutet |
|---|---|---|
| Hole Cards | 1 private Karte + 1 gewählte Marktkarte | Die Handstärke hängt jetzt von einer **eigenen Entscheidung** ab, nicht nur vom Zufall. |
| Kein Clash | Jeder sieht eine Karte des Gegners | Die Range des Gegners besteht nur aus **einer** unbekannten Karte: preflop 48 Möglichkeiten, am River 43. Sie lässt sich **vollständig aufzählen**. |
| Clash | Beide bekommen eine verdeckte Zufallskarte | Normales Hold'em mit 3 toten Karten, keiner sieht etwas. |
| Dritte Marktkarte | Ist aus dem Spiel | Toter Outs-Blocker; muss bei jeder Equity-Rechnung als `dead` übergeben werden. |
| Pick-Timing | Gleichzeitig, vor jeder Aktion, 100 ms | Ein **Simultanspiel** (Chicken): Wenn beide auf die beste Karte gehen, bekommt sie keiner. |
| Pick wird gezeigt | `my_pick`, `opp_pick`, `clash` | Der Pick des Gegners **verrät etwas über seine verdeckte Karte** (z. B. eine niedrige Karte statt dem Ass → wahrscheinlich ein Paar). |
| Stacks | 100 Chips = 50 BB, jede Hand neu | Mittlere Tiefe: 3-Bet-Pots werden schnell zu All-ins (SPR < 2). |
| Zeit | 100 ms pro Antwort, Bank = 15 ms/Deal + 500 ms | Im Mittel nur **~3–5 ms pro Entscheidung**. Teure Monte-Carlo-Rechnung bei jeder Aktion sprengt die Bank → Lookup-Tabellen + kleine Sims. |
| Fehler | Ungültig/zu spät = Check/Fold, zählt als Fault | Jeder Pfad braucht `try/except` und einen sicheren Fallback. |
| Wertung | Duplicate, bb/100, gedeckelt auf ±150 | Kartenglück fällt raus. Gegen schwache Bots bringt Maximieren über +150 nichts; **robuste** Strategie gegen alle Gegner ist wichtiger. |

### 1.1 Die wichtigsten Zahlen (aus den Tabellen)

**Dominanz durch die offene Karte.** Die Equity hängt extrem davon ab, welche Karte des Gegners
offen liegt (`tables/t1_vs_known.csv`, 6 000 Sims, ±0,006):

| Meine Hand | Gegner zeigt A | Gegner zeigt K | Gegner zeigt 5 | Gegner zeigt 2 |
|---|---|---|---|---|
| A5o | **0,37** | 0,58 | 0,70 | 0,64 |
| A2o | **0,35** | 0,56 | 0,55 | 0,70 |
| K2o | 0,32 | **0,34** | 0,53 | 0,65 |
| QJo | 0,39 | 0,38 | 0,60 | 0,63 |
| T9s | 0,42 | 0,42 | 0,61 | 0,62 |
| 55 | 0,57 | 0,56 | 0,70 | 0,73 |
| AKo | 0,70 | 0,71 | 0,64 | 0,66 |

→ Ein Ass mit schwachem Kicker ist gegen ein offenes Ass fast Müll. Die normale
Preflop-Rangliste (`mcc.preflop_strength`) ist hier **falsch**, man muss immer gegen die offene
Karte rechnen.

**Clash-Wert** (`tables/t2_clash.csv`): Bei einem Clash zählt nur noch die eigene Karte.
Ass 0,62 · König 0,58 · Dame 0,56 · … · 7 0,48 · 2 0,42.

**Pick-Simulation** (2 500 Deals, echte 2-gegen-2-Equity, Gegner pickt gierig wie im Beispiel):

| Unsere Pick-Strategie | Equity | Clash-Rate |
|---|---|---|
| gierig (wie Beispiel-Bot) | 0,501 | 73 % |
| EV-Modell (Tabelle A unten, β = 40) | 0,503 | 73 % |
| zufällig | 0,438 | 34 % |

Folgerungen:
1. Ein schlechter Pick kostet viel (−6 % Equity), ein cleverer Pick bringt gegen einen gierigen
   Gegner nur wenig. Der Pick muss **solide** sein, der Hauptgewinn liegt im Setzen.
2. Gegen gierige Bots sind **~3 von 4 Händen ein Clash**. Der Clash-Zweig (normales Hold'em mit
   toten Karten) ist also häufiger als der „offene Karte“-Zweig. Beide Zweige brauchen eigene
   Tabellen.

### 1.2 Schwächen des Beispiel-Bots (vermutlich ähnlich bei Hausbots)

| Verhalten des Beispiels | Ausnutzen |
|---|---|
| Pickt deterministisch `max(preflop_strength)` | Sein Pick ist vorhersagbar → wir können seine verdeckte Karte eingrenzen (Tabelle B) und Clashs gezielt suchen oder meiden. |
| Übergibt unsere offene Karte als `dead`, rechnet also gegen eine Zufallshand | Er unterschätzt uns, wenn unsere offene Karte das Board trifft → dort **groß valuebetten**, nicht bluffen. |
| Raist nur mit Equity > 0,7 und nur Min-Raise | Sein Raise = starke Hand → gegen ihn Range eng machen (`minraiser_keep_top`), mittlere Hände folden. |
| Setzt nie ohne Stärke, checkt sonst | Sein Check = schwach → Stab-/Bluff-Frequenz nach seinem Check erhöhen. |
| Callt, wenn Equity > Pot Odds | Gegen große Bets braucht er mehr Equity → Value-Bets eher groß, Bluffs eher selten. |

---

## 2. Ablauf einer Entscheidung

```
pick(state)
  └─ Tabelle A (Pick-EV) ──────────────► Index 0/1/2

act(state)
  1. Zweig wählen:  clash?  → Zweig C (2 unbekannte Gegnerkarten)
                    sonst   → Zweig K (Gegnerkarte market[opp_pick] bekannt, 1 unbekannte)
  2. Gegner-Range gewichten:  Tabelle B (Pick-Inferenz) × Tabelle C (Aktionen)
  3. Equity gegen diese Range:  preflop Lookup (t1 / t0), postflop Sims bzw. River exakt
  4. Equity × Realisierung → Bucket B0..B5          (Tabelle D)
  5. Situation bestimmen → Zeile in Tabelle E/F      (Frequenzen ziehen)
  6. Modifikatoren (Tabelle G) und Gegnertyp (Tabelle H) anwenden
  7. Größe aus Tabelle I, dann auf [min_raise, max_raise] klemmen
  8. Legalitäts-/Zeit-Guard (Tabelle J)
```

---

## 3. Tabelle A – Pick

Für jede Marktkarte *i* (Gegner-Pick *b* mit Wahrscheinlichkeit *P(b)*):

```
EV(i) = Σ_b P(b) · U(i, b)
U(i, b) = t1[ meine Hand (h, m_i) ][ Rang von m_b ]      wenn i ≠ b
U(i, i) = t2[ Rang von h ] + clash_value_offset         Clash
P(b)    ∝ exp( opp_beta · Ø t0[(X, m_b)] )               Gegner-Modell, X = seine unbekannte Karte
Pick    = argmax EV(i);  mit Wahrscheinlichkeit random_eps zweitbeste Wahl
```

Damit ist der Pick-Effekt „Karte nehmen“ **und** „Karte dem Gegner verweigern“ abgedeckt: Die
Karte, die der Gegner bekommt, steckt in `t1[...][Rang von m_b]`.

Faustregeln, die das Modell liefert (gegen einen gierigen Gegner, β = 40):

| Situation | Typische Wahl | Grund |
|---|---|---|
| Eine Marktkarte macht ein Paar mit meiner Karte | Paar-Karte (5d bei Markt 5c/Ah/Kh → 5c) | Paar schlägt alles andere; der Gegner nimmt fast nie die Paar-Karte → kein Clash. |
| Ich habe eine Bildkarte, Markt hat ihr Paar und ein Ass | Paar-Karte (Qs bei Ah/Qd/3c → Qd) | QQ gegen ein offenes Ass: 0,66. |
| Kleine eigene Karte, Ass im Markt | Ass, bewusst in den Clash (2c bei Ad/Kh/Qs → Ad) | Clash nimmt dem Gegner das Ass weg; die Alternative wäre K2 gegen ein offenes Ass. |
| Ich habe ein Ass, Markt hat ein zweites Ass und einen König | knapp: Ad 0,671 gegen Kc 0,678 | Das zweite Ass würde zu 78 % geclasht. |

| Parameter | Default | Bedeutung | Lernen |
|---|---|---|---|
| `opp_beta` | 40 | Wie gierig der Gegner pickt (0 = zufällig) | Online: Anteil der Gegner-Picks, die = gierige Wahl sind (siehe Abschnitt 6) |
| `deny_weight` | 1,0 | Gewicht der Verweigerung (U skaliert für b ≠ i) | Offline-Grid |
| `clash_value_offset` | 0,0 | Clash attraktiver (>0) oder unattraktiver machen | Offline-Grid |
| `random_eps` | 0,05 | Zufallsanteil, damit andere Teams uns nicht aus den Logs lesen | fest |
| `pair_bonus` | 0,0 | Extra-Equity für Paar-Picks (Info-Effekt) | Offline-Grid |

Laufzeit: 3 × 48 Lookups, < 1 ms. `Ø t0[(X, m_b)]` hängt nur vom Rang ab und lässt sich
vorberechnen (13 Werte).

---

## 4. Tabelle B – Was verrät der Pick des Gegners? (nur Zweig K)

Für jede mögliche verdeckte Gegnerkarte X (48 Stück):

```
w_pick(X) = max( pick_likelihood_floor,  P(opp_pick | X) )
P(b | X)  = softmax_b( opp_beta · t0[(X, m_b)] )
```

| Beobachtung | Folge für die Range |
|---|---|
| Gegner nimmt die höchste Karte (gierig) | Wenig Info, Range bleibt breit. |
| Gegner nimmt eine **niedrige** Karte, obwohl ein Ass/Bild da ist | X ist sehr wahrscheinlich dieselbe Rangstufe (Paar) oder passt zu dieser Karte. |
| Clash | Der Gegner wollte dieselbe Karte → seine Karte h2 passt zu ihr; gleiche Formel, wirkt im Zweig C auf h2. |

`use_pick_inference = false` schaltet das ab (z. B. gegen zufällig pickende Gegner, β ≈ 0).

---

## 5. Tabelle C – Range-Gewichte nach Gegneraktion

Die X-Kandidaten werden nach Stärke sortiert (preflop: `t0` von (offene Karte, X);
postflop: Handwert mit dem Board). „Keep top q“ heißt: die besten q Anteile behalten Gewicht 1,
der Rest bekommt `range_floor_weight` (= Bluff-Anteil des Gegners).

| Gegneraktion | Parameter | Default q |
|---|---|---|
| Preflop Open/Raise | `preflop_raise_keep_top` | 0,45 |
| Preflop 3-Bet oder mehr | `preflop_3bet_keep_top` | 0,20 |
| Preflop Limp/Call (deckelt oben) | `preflop_limp_cap_top` | 0,85 (oberste 15 % abgewertet) |
| Postflop Bet ≤ ½ Pot | `post_bet_small_keep_top` | 0,60 |
| Postflop Bet > ½ Pot | `post_bet_big_keep_top` | 0,40 |
| Postflop Raise | `post_raise_keep_top` | 0,20 |
| All-in | `post_allin_keep_top` | 0,25 |
| Check (deckelt oben) | `check_cap_top` | 0,90 |

Gegen einen erkannten Min-Raiser (Tabelle H) gilt `minraiser_keep_top` = 0,30, gegen einen
Maniac wird q mit `maniac_keep_top_mult` multipliziert.

Im Zweig C (2 unbekannte Karten) gilt dieselbe Tabelle; die Range wird dort durch Gewichtung der
Monte-Carlo-Samples statt durch Aufzählen umgesetzt.

---

## 6. Tabelle D – Equity und Buckets

**Equity-Berechnung (Zeitbudget beachten):**

| Straße | Zweig K (1 unbekannte Karte) | Zweig C (2 unbekannte Karten) |
|---|---|---|
| Preflop | Lookup `t1[Hand][offener Rang]`, mit B/C-Gewichten nachgeschärft | Lookup `t0[Hand]` |
| Flop | `flop_sims` = 150 Samples (X + Turn + River) | 150 Samples |
| Turn | `turn_sims` = 150 Samples | 150 Samples |
| River | **exakt**: alle 43 X aufzählen, gewichtet (< 0,3 ms) | 150 Samples |

Tote Karten immer: alle Marktkarten, die nicht in meiner Hand sind. Im Zweig K ist die offene
Gegnerkarte **nicht tot**, sondern fest in der Gegnerhand: `mcc.equity` kann das nicht
abbilden, deshalb eigener Evaluator (z. B. `mini_holdem/cards.py`, 4,5 µs pro Bewertung).

Danach: `E_eff = E · oop_realization` (0,92, wenn ich out of position bin), sonst
`ip_realization` (1,0).

**Buckets** (`buckets_preflop`, `buckets_postflop`):

| Bucket | Preflop E_eff | Postflop E_eff | Bedeutung |
|---|---|---|---|
| B0 | < 0,38 | < 0,30 | Müll, nur Bluff-Material |
| B1 | 0,38–0,46 | 0,30–0,45 | schwach / Draw |
| B2 | 0,46–0,53 | 0,45–0,55 | marginal, Showdown-Wert |
| B3 | 0,53–0,60 | 0,55–0,65 | gut |
| B4 | 0,60–0,70 | 0,65–0,80 | stark |
| B5 | ≥ 0,70 | ≥ 0,80 | Monster |

`call_if_price` heißt: callen, wenn `E_eff > to_call / (pot + to_call) + call_price_margin`,
sonst folden.

---

## 7. Tabelle E – Preflop

Werte = Wahrscheinlichkeiten pro Zeile (Summe 1). `raise` nutzt die Größe aus Tabelle I.

**E1 Button, erste Aktion (to_call = 1)** – `preflop_button_first_in`

| Bucket | raise | call (Limp) | fold |
|---|---|---|---|
| B5 | 0,80 | 0,20 | – |
| B4 | 1,00 | – | – |
| B3 | 0,75 | 0,25 | – |
| B2 | 0,25 | 0,60 | 0,15 |
| B1 | 0,12 | 0,33 | 0,55 |
| B0 | 0,08 | 0,07 | 0,85 |

**E2 Big Blind nach Limp (to_call = 0)** – `preflop_bb_vs_limp`

| Bucket | raise | check |
|---|---|---|
| B5 | 0,85 | 0,15 |
| B4 | 0,80 | 0,20 |
| B3 | 0,45 | 0,55 |
| B2 | 0,10 | 0,90 |
| B1 | 0,08 | 0,92 |
| B0 | 0,05 | 0,95 |

**E3 gegen Open/Raise** – `preflop_vs_raise`

| Bucket | 3-Bet | call | call_if_price | fold |
|---|---|---|---|---|
| B5 | 0,75 | 0,25 | – | – |
| B4 | 0,40 | 0,60 | – | – |
| B3 | 0,10 | 0,90 | – | – |
| B2 | – | – | 1,00 | – |
| B1 | 0,06 | – | 0,40 | 0,54 |
| B0 | 0,04 | – | – | 0,96 |

**E4 gegen 3-Bet / 4-Bet** – `preflop_vs_reraise`

| Bucket | jam | call | call_if_price | fold |
|---|---|---|---|---|
| B5 | 1,00 | – | – | – |
| B4 | 0,50 | 0,50 | – | – |
| B3 | – | – | 1,00 | – |
| B0–B2 | – | – | – | 1,00 |

Regel `jam_if_raise_over_stack_frac` (0,40): Würde ein Raise mehr als 40 % des Reststacks
kosten, wird stattdessen All-in gegangen (bei 50 BB ist man sonst ohnehin pot-committed).

---

## 8. Tabelle F – Postflop

Situation nach `to_call` und Größe der Gegner-Bet relativ zum Pot vor der Bet.

**F1 niemand hat gesetzt (to_call = 0)** – `postflop_unbet`

| Bucket | bet_big (1,0 Pot) | bet_mid (0,66) | bet_small (0,33) | check |
|---|---|---|---|---|
| B5 | 0,55 | 0,25 | – | 0,20 |
| B4 | – | 0,55 | 0,25 | 0,20 |
| B3 | – | – | 0,45 | 0,55 |
| B2 | – | – | 0,15 | 0,85 |
| B1 (Draws) | – | 0,10 | 0,30 | 0,60 |
| B0 (Bluff) | 0,08 | 0,20 | – | 0,72 |

B0 und B1 bluffen, B2 checkt (Showdown-Wert, Bluffen verschenkt ihn). Am River gibt es keine
Draws mehr: Bluff-Frequenzen × `river_bluff_mult` (0,8).

**F2 gegen Bet ≤ ½ Pot** – `postflop_vs_small_bet`

| Bucket | raise | call | call_if_price | fold |
|---|---|---|---|---|
| B5 | 0,60 | 0,40 | – | – |
| B4 | 0,30 | 0,70 | – | – |
| B3 | – | 1,00 | – | – |
| B2 | – | – | 1,00 | – |
| B1 | 0,10 | – | 0,60 | 0,30 |
| B0 | 0,06 | – | – | 0,94 |

**F3 gegen Bet > ½ Pot** – `postflop_vs_big_bet`

| Bucket | raise | call | call_if_price | fold |
|---|---|---|---|---|
| B5 | 0,55 | 0,45 | – | – |
| B4 | 0,15 | 0,85 | – | – |
| B3 | – | – | 1,00 | – |
| B2 | – | – | 0,70 | 0,30 |
| B1 | 0,04 | – | – | 0,96 |
| B0 | – | – | – | 1,00 |

**F4 gegen Raise / All-in** – `postflop_vs_raise`

| Bucket | jam | call | call_if_price | fold |
|---|---|---|---|---|
| B5 | 0,70 | 0,30 | – | – |
| B4 | – | – | 1,00 | – |
| B3 | – | – | 0,60 | 0,40 |
| B0–B2 | – | – | – | 1,00 |

Wichtig: Der Bucket wird **nach** der Range-Gewichtung aus Tabelle C berechnet. Eine Hand, die
gegen eine Zufallshand B4 wäre, rutscht gegen eine Raise-Range oft auf B2. Die Tabellen F3/F4
sind darum schon „vorsichtig genug“ und nicht zusätzlich verschärft.

---

## 9. Tabelle G – Bazaar-Modifikatoren

Werden nach dem Ziehen aus E/F auf die Bluff-Anteile (Bet/Raise aus B0/B1) bzw. die Call-Schwelle
angewendet. Überschüssige Wahrscheinlichkeit geht auf check/fold.

| Bedingung | Wirkung | Parameter |
|---|---|---|
| **Offene Gegnerkarte paart das Board** (er hat mindestens dieses Paar, sichtbar) | Bluffs × 0,4; Call-Schwelle +0,04 | `opp_known_pairs_board_*` |
| **Meine offene Karte paart das Board** (er sieht mein Paar) | Bluffs × 1,5 (glaubwürdig); Value-Bet eher `post_mid` statt groß, weil er das Paar sieht | `my_known_pairs_board_*` |
| Gegen Beispiel-artige Bots bei meinem offenen Board-Paar | statt dessen **groß** valuebetten (er rechnet unsere Karte als tot) | aus Tabelle H, Typ „Station/Pot-Odds“ |
| Turn/River-Scare-Card (Threat steigt, `mini_holdem/abstraction.py`) | Bluffs × 1,4 | `scare_card_bluff_mult` |
| Board-Threat = 2 (Paar + Flush/Straße möglich) | Bluffs × 0,7 | `board_threat2_bluff_mult` |
| Clash-Zweig | Bluffs × 1,0 (Startwert, separat lernbar) | `clash_bluff_mult` |
| River | Bluffs × 0,8 | `river_bluff_mult` |

---

## 10. Tabelle H – Gegnertyp (online lernen, innerhalb einer Hälfte)

Ab `min_hands` = 30 Händen. Statistiken pro Gegner mitzählen: Fold auf Bet, Aggression
(Bets+Raises / alle Aktionen), Pick = gierige Wahl, Showdown-Hände pro Aktion.

| Typ | Erkennung | Anpassung |
|---|---|---|
| Station | Fold auf Bet < 0,25 | Bluffs × 0,2; Value-Bucket-Grenze um −0,05 (dünner valuebetten), große Größen |
| Nit | Fold auf Bet > 0,60 | Bluffs × 1,8 |
| Maniac | Aggression > 0,55 | Call-Schwelle −0,04, Range-q × 1,6, weniger bluffen, mehr Bluff-Catcher |
| Min-Raiser (Beispiel-Typ) | ≥ 80 % seiner Raises = `min_raise` | Raise-Range q = 0,30; nach seinem Check stechen |
| Unbekannt | < 30 Hände | Defaults |

---

## 11. Tabelle I – Größen

| Aktion | Größe | Parameter |
|---|---|---|
| Open als Button | 2,5 BB (raise to 5) | `open_bb` |
| Raise gegen Limp | 4 BB (raise to 8) | `iso_vs_limp_bb` |
| 3-Bet | 3 × Gegner-Raise | `threebet_mult` |
| 4-Bet | 2,3 × | `fourbet_mult` |
| Postflop Bet klein/mittel/groß | 0,33 / 0,66 / 1,0 × Pot | `post_small/mid/big` |
| Postflop Raise | 3 × Gegner-Bet | `raise_mult` |
| SPR < 1,5 | jede Bet/Raise wird All-in | `jam_if_spr_below` |

Danach immer: `amount = int(min(max(amount, min_raise), max_raise))`. Steht nur All-in als Raise
zur Wahl, ist `min_raise == max_raise`.

---

## 12. Tabelle J – Sicherheit und Zeit

| Lage | Verhalten |
|---|---|
| Normal | Wie oben, Ziel < `max_ms_per_action` (40 ms), typisch 1–3 ms |
| `clock_ms` < `low_bank_ms` (250) | Sims halbieren, River weiter exakt |
| `clock_ms` < `panic_bank_ms` (80) | Keine Sims mehr, nur Preflop-Lookup bzw. letzter Bucket |
| Exception irgendwo | `check` wenn legal, sonst `call` wenn E > Pot Odds, sonst `fold` |
| Pick-Exception | `default_pick` (0) zurückgeben, nie `None` |
| Feld fehlt | Immer `state.get("market", [])`, `state.get("clash", True)` usw. |
| Aktion nicht in `legal` | Fallback-Kette raise → call → check → fold |

Tabellen (`tables.json`) in `__init__` bzw. `on_match_start` laden, nicht pro Hand.

---

## 13. Wie die Parameter am besten gelernt werden

**Stufe 1 – offline, sofort (Grid/Bandit-Suche).**
Einen lokalen Bazaar-Simulator bauen (der `mini_holdem/game.py` um Markt, Pick und Clash
erweitert) und den Bot im **Duplicate-Format** gegen eine Gegner-Sammlung spielen lassen:
Beispiel-Bot, Station, Nit, Maniac, Zufalls-Picker und den eigenen Bot. Pro Lauf genau einen
Parameterblock variieren (z. B. `postflop_unbet.B0`), Ziel = **mittleres** bb/100 über alle
Gegner, jeweils auf ±150 gedeckelt wie in der echten Wertung. Reihenfolge nach Hebel:
1. `buckets_postflop` / `buckets_preflop`
2. Bluff-Frequenzen (B0/B1 in F1) und `call_price_margin`
3. Range-q-Werte in Tabelle C
4. Pick-Parameter (kleinster Hebel, siehe 1.1)

**Stufe 2 – online, im Match.**
`opp_beta` und der Gegnertyp (Tabelle H) werden pro Hälfte aus den beobachteten Picks,
Aktionen und Showdowns geschätzt. Speicher wird zwischen den Hälften gelöscht, also nur
innerhalb einer Hälfte lernen.

**Stufe 3 – MCCFR (der Ansatz aus diesem Repo).**
`mini_holdem` auf Bazaar erweitern: Pick als Simultanknoten (beide Spieler mit Regret-Matching
über 3 Aktionen), Info-Set = (eigene Karte, Markt-Isomorphie-Klasse); postflop bleibt die
v2-Abstraktion und bekommt zusätzlich die Merkmale „offene Gegnerkarte paart Board“ und „meine
offene Karte paart Board“. Die gelernte Durchschnittsstrategie ersetzt dann die
Frequenzen in E/F, Struktur und Parameter-Datei bleiben gleich.

**Aus den Matches lernen.** Nach jedem Match zeigen die beiden Hälften alle Gegnerkarten, auch
gefoldete. Daraus: pro Gegner prüfen, ob `opp_beta`, die Range-q-Werte und die
Bluff-Häufigkeit stimmen, und die Defaults in `params.json` anpassen. Andere Teams lesen unsere
Karten genauso – deshalb gemischte Frequenzen statt fester Regeln und `random_eps` beim Pick.

---

## 14. Dateien

| Datei | Inhalt |
|---|---|
| `params.json` | Alle Parameter dieses Dokuments |
| `build_tables.py` | Erzeugt die Equity-Tabellen; `--demo` zeigt Pick-Beispiele für 3 Gegnermodelle |
| `tables/t0_vs_random.csv` | 169 Hände gegen Zufallshand |
| `tables/t1_vs_known.csv` | 169 Hände × 13 offene Gegnerkarten (Zweig K, preflop) |
| `tables/t2_clash.csv` | Clash-Equity nach eigener Karte |
| `tables/tables.json` | Alles als Lookup für den Bot |

Die Tabellen hier sind mit `python3 bazaar/build_tables.py 6000` gebaut (≈ 35 s auf 4 Kernen, Rauschen ±0,006).
