# Strategie des MCC-Bots (`bot.py`)

## 1. Kurzfassung

`bot.py` ist ein Heads-up-No-Limit-Hold'em-Bot in einer einzigen Python-Datei mit der Klasse `Bot`, genau wie der Starter-Bot. Er nutzt nur die Standardbibliothek und `mcc`.

Eine gespeicherte MCCFR-Strategietabelle (bei uns 9 MB) oder schwere Simulationen sind auf der Plattform nicht möglich. Das Zeitkonto beträgt nur **800 ms pro Hälfte** (20 Deals), im Schnitt also wenige Millisekunden pro Entscheidung. Außerdem erlaubt die Engine beliebige Einsatzgrößen und hat andere Stacks als unser Trainingsspiel.

Deshalb haben wir die **Erkenntnisse aus unseren MCCFR-Experimenten** (`mini_holdem/`) in eine kompakte Regel-Strategie übersetzt. Die Bausteine:
- weite Heads-up-Ranges vor dem Flop
- board-bewusste Handstärke
- vorsichtiges Callen gegen große Einsätze auf gefährlichen Boards
- gemischte Bluffs, besonders auf Schreckkarten
- ein einfaches Gegnermodell
- ein striktes Zeitmanagement
- **Runde 1 „Bazaar“:** Kartenwahl über `pick()` und Equity gegen die bekannte Gegnerkarte (Abschnitt 4)

## 2. Woher die Strategie kommt

| MCCFR-Erkenntnis | Zahlen aus unseren Tests | Umsetzung in `bot.py` |
|---|---|---|
| Heads-up spielt man **weit**: Der MCCFR-Bot foldete als Small Blind fast nur Müll (72o, 32o), mischte Limps und Raises mit starken Händen und shovte z. B. A5o häufig. | NIT (12 % der Hände) verlor gegen den Bot ~33 BB/100, TAG (25 %) ~23 BB/100 | `_preflop`: SB spielt alles ab Stärke 0.40, raist ab 0.57 und mischt im Bereich 0.50–0.57 (`pre_open_mix_freq`) |
| **Gemischte Strategien** statt fester Regeln: CFR spielt dieselbe Hand mal so, mal so. | Bluff-Anteil in Self-Play ~35 % mit schwachen Händen, wenn niemand gesetzt hat | Zufallszahl `r` pro Entscheidung; `bluff_base`, `cbet_bluff`, `pre_iso_bluff_freq`, `pre_3bet_bluff_freq` |
| **„Nur das Board spielt“** ist viel schwächer, als die Equity gegen eine Zufallshand sagt (A5 auf 8-8-6-6-J: 63 % gegen eine Zufallshand, real Ass-hoch). | v1 callte dort ein All-in in **66 %** der Fälle, v2 mit Board-Merkmalen nur in **9 %** | `board_features()` und `board_only_penalty` (−0.10 pro Gefahrenstufe, wenn die eigenen Karten nichts beitragen) |
| Menschen bluffen große All-ins auf gefährlichen Boards selten. | „Menschen-Annahme“ senkte die Calls auf ~3 % | `human_allin_penalty` bei großem Einsatz, Gefahr > 0 und ohne eigenen Beitrag |
| Ein Bluff ist am glaubwürdigsten, wenn eine **Schreckkarte** kommt und vorher niemand Stärke gezeigt hat. | v2 hat das noch nicht selbst gelernt (34 % vs. 36 %); deshalb hier als Regel | `scare_bluff_bonus` (+0.25), wenn eine Schreckkarte kam und die Straße davor durchgecheckt wurde |
| Feste Regel-Gegner verlieren gegen eine robuste Strategie, auch ohne Lesen des Gegners. | Wechsel-Spieler (Taktikwechsel alle 2 Hände): +53 BB/100 | Grundstrategie bleibt stabil; das Gegnermodell justiert nur leicht nach |

## 3. Ablauf einer Entscheidung

`act(state)` startet die Zeitmessung und ruft `_decide` auf. Das Ergebnis läuft immer durch `_safe`. Bei jeder Exception greift `_fallback`. Am Ende wird die verbrauchte Zeit vom Konto abgezogen.

`_track` aktualisiert vorher das Handgedächtnis und das Gegnermodell (siehe Abschnitt 6).

### Preflop (`_preflop`)

Stärke `s = _preflop_strength(state)`. Normalerweise ist das `mcc.preflop_strength(hole)`, also die Gewinnchance gegen eine Zufallshand (etwa 0.30–0.85). In der Bazaar-Runde wird stattdessen gegen die bekannte Gegnerkarte simuliert (Abschnitt 4). Die Hand gilt als „geraist“, wenn `opp_street_bet > big_blind`.

| Situation | Erkennung | Aktion |
|---|---|---|
| **SB, first in** | nicht geraist, `to_call > 0` | Raise auf **3 BB**, wenn `s ≥ 0.57`, oder mit 35 % Wahrscheinlichkeit, wenn `s ≥ 0.50`; Call (Limp), wenn `s ≥ 0.40`; sonst Fold |
| **BB nach Limp** | nicht geraist, `to_call == 0` | Raise auf **4 BB**, wenn `s ≥ 0.60`, oder als Bluff mit 12 % im Bereich 0.45–0.55; sonst Check |
| **Gegen einen Raise** | `opp_street_bet > big_blind` | Re-Raise, wenn `s ≥ 0.67`, oder als Bluff mit 8 % im Bereich 0.55–0.60. Ist `to_call < 35 %` des Reststacks, geht er auf **3× den Gegner-Einsatz**, sonst All-in. Ansonsten Call, wenn `s > Pot-Odds + 0.03`. Ist der Call ≥ 40 % des Reststacks, liegt die Marge bei +0.08. Sonst Fold. |

### Postflop (`_postflop`)

1. **Equity:** `_equity` holt die Gewinnchance über `mcc.equity` gegen eine Zufallshand, mit so vielen Simulationen, wie das Zeitkonto erlaubt. Kennt der Bot eine Gegnerkarte (Bazaar), simuliert er mit dem eigenen `sim_equity`. Reicht das Konto nicht, greift `quick_strength`.
2. **Board-Merkmale** (`board_features`, gleiche Definition wie `mini_holdem/abstraction.py`):
   - `threat` (0–2): Board gepaart (Full House möglich), drei Karten einer Farbe (Flush möglich), drei Ränge in einem 5er-Fenster (Straße möglich); begrenzt auf 2.
   - `scare`: Die letzte Karte (Turn/River) hat `threat` erhöht.
   - `improved`: Die eigenen Karten ergeben eine bessere Handkategorie als das Board allein.
3. **Bereinigte Stärke:** `adj = eq − 0.10 × threat`, falls `improved == False`.

**Niemand hat gesetzt (`to_call == 0`):**

| Bereinigte Stärke | Aktion |
|---|---|
| `adj ≥ 0.80` (stark) | Bet **75 % Pot** |
| `adj ≥ 0.65` (gut) | Bet **50 % Pot** mit 75 %, sonst Check |
| `adj ≥ 0.45` (mittel) | Auf dem Flop mit 25 % Bet **33 % Pot**, sonst Check (Pot-Kontrolle) |
| schwach | Bluff mit Wahrscheinlichkeit `p`, sonst Check |

So entsteht `p`:
- Grundwert: Auf dem Flop als Preflop-Aggressor `cbet_bluff = 0.40`, sonst `bluff_base = 0.15`.
- Schreckkarten-Bonus: `+0.25`, wenn `scare` und die vorherige Straße durchgecheckt wurde (Gegner hat nicht gesetzt und wir haben nicht erhöht).
- Gegnermodell: Foldet der Gegner selten (< 30 %), gilt `p × 0.4`. Foldet er oft (> 55 %), gilt `p × 1.4`.
- Obergrenze 0.75.
- Bluff-Größe: 66 % Pot bei einer Schreckkarte, sonst 50 % Pot.

**Gegen einen Einsatz (`to_call > 0`):**
1. **Range-Abschlag:** `adj −= 0.12 × min(Einsatz/Pot, 1.5)`. Ein Einsatz bedeutet eine stärkere Range als eine Zufallshand.
2. **Großer Einsatz** liegt vor, wenn er ≥ 75 % des Pots vor dem Einsatz beträgt oder ≥ 90 % des Reststacks. Dann gilt bei `threat > 0` und ohne eigenen Beitrag zusätzlich `human_allin_penalty` (−0.10).
3. **Gegnermodell:** Bei Aggressionsquote > 0.5 gibt es `+0.05`, weil der Gegner öfter blufft. Bei < 0.2 gibt es `−0.05`, weil seine Einsätze dann echt sind.
4. **Raise** auf Pot-Größe bei `adj ≥ 0.85`. Auf dem Flop gibt es zusätzlich mit 8 % einen Semi-Bluff-Raise mit `eq` zwischen 0.35 und 0.65, außer bei großem Einsatz.
5. **Call**, wenn `adj > Pot-Odds + 0.03`, sonst **Fold**.

### Einsatzgrößen (`_bet`, `_raise_to`)

- `_bet(frac)` setzt das Ziel auf `opp_street_bet + frac × (pot + to_call)`. Das ist ein Einsatz bzw. Raise in Höhe von `frac` des Pots nach dem Call und als „raise to“ auf dieser Straße angegeben.
- `_raise_to` begrenzt auf `[min_raise, max_raise]`. Liegt der Betrag bei ≥ 70 % von `max_raise`, geht der Bot gleich **All-in**, um nicht halb committed zu sein.
- Ist kein Raise erlaubt, callt bzw. checkt er stattdessen.
- Nebenbei merkt er sich, ob er auf dieser Straße erhöht hat und ob er Preflop-Aggressor war. Flop- und Turn-Bets ohne All-in vermerkt er für das Gegnermodell.

### Sicherheitsnetz (`_safe`, `_fallback`)

- `_safe` gibt **nie** eine illegale Aktion zurück:
  - Raise-Beträge werden in den erlaubten Bereich geklemmt.
  - Ist Raise nicht erlaubt, wird gecallt.
  - Statt zu folden wird gecheckt, wenn Checken gratis ist.
  - Sonst greift die Reihenfolge Check → Call → Fold.
- `_fallback` greift bei jeder Exception in der Entscheidungslogik und wählt Check → Call → Fold.

## 4. Runde 1: Bazaar

**Regel:** Jeder Spieler bekommt **eine** private Karte. Die zweite wählt er aus **drei offenen Marktkarten**: Die Engine ruft `pick(state)` auf, die Antwort ist ein `int` von 0 bis 2.
- **Verschiedene Wahl:** Jeder kennt **eine Karte des Gegners** (dessen Marktkarte). Die dritte Marktkarte ist tot.
- **Gleiche Wahl (Clash):** Alle drei Marktkarten sind tot, und jeder bekommt eine zufällige private zweite Karte.
- `act()` bekommt zusätzlich `market`, `my_pick`, `opp_pick` und `clash`. `mcc.equity` akzeptiert in dieser Runde `dead=[...]`.

### `pick()`: welche Marktkarte?

`pick()` misst die Zeit, ruft `_pick` auf und gibt **immer** eine gültige Zahl zurück. Bei einer Exception oder einem ungültigen Wert (kein `int`, ein `bool` oder außerhalb 0–2) gibt sie `0` zurück. Die Zeit geht aufs Konto. `_pick` eröffnet über `_start_hand` die neue Hand.

1. **Modell der Gegnerwahl:** Der Gegner will vermutlich die wertvollste Karte. Für jede Marktkarte `m` gilt das Gewicht `e^(rank_value[Rang(m)] / 0.03)`, normiert zu `p_opp` (Softmax mit Temperatur 0.03). `rank_value[r]` ist die durchschnittliche Preflop-Stärke einer Karte vom Rang `r` mit einer beliebigen zweiten Karte. Die Tabelle wird beim Start in `_rank_values()` aus `mcc.preflop_strength` berechnet, außerhalb des Zeitkontos.
2. **Wert ohne Clash:** Für jede eigene Wahl `i` und jede mögliche Gegnerwahl `j ≠ i` simuliert `sim_equity` die Gewinnchance von `[meine Karte, market[i]]` gegen eine Gegnerhand mit **bekannter Karte `market[j]`**. Die dritte Marktkarte gilt als tot. Die Ergebnisse werden mit `p_opp[j]` gewichtet.
3. **Clash-Wert:** Wählen beide dieselbe Karte, bekommt der Bot eine Zufallskarte. Als Wert gilt deshalb `rank_value` der eigenen privaten Karte.
4. **Erwartungswert:** `EV(i) = (1 − p_opp[i]) × Wert ohne Clash + p_opp[i] × Clash-Wert`. Gewählt wird das `i` mit dem höchsten EV.
5. **Wenig Zeit:** Die Simulationen pro Kandidat sind `Budget / (own_cost × 1.3) / 4`, aufgeteilt auf zwei Gegnerwahlen. Sind es weniger als 20, nimmt der Bot statt der Simulation `mcc.preflop_strength([meine Karte, market[i]])`, also den Tabellenwert gegen eine Zufallshand.

### `market_info(state)`: bekannte und tote Karten

Liefert `(bekannte Gegnerkarte oder None, tote Karten)`. Alle Felder werden mit `state.get(...)` gelesen, deshalb funktioniert die Funktion in jeder Runde und gibt ohne Markt `(None, [])` zurück.
- Tote Karten sind alle Marktkarten, die nicht in der eigenen Hand sind.
- Bei Clash, fehlendem oder ungültigem `opp_pick` ist keine Karte bekannt. Alle Marktkarten außerhalb der eigenen Hand sind dann tot, bei einem Clash also alle drei.
- Sonst ist `market[opp_pick]` die bekannte Gegnerkarte und wird aus der Liste der toten Karten genommen.

### Stärke gegen die bekannte Karte

- **Preflop** (`_preflop_strength`): Mit bekannter Gegnerkarte simuliert `sim_equity` gegen genau diese Karte und eine zufällige zweite, mit den toten Karten ausgeschlossen. Sind weniger als `min_sims` Simulationen bezahlbar, nimmt der Bot die Preflop-Tabelle.
- **Postflop** (`_equity`): Mit bekannter Karte gilt dasselbe, nur mit Board. Ohne Zeit greift `quick_strength`, das die bekannte Karte nicht berücksichtigt.
- **Clash:** Ohne bekannte Karte, aber mit toten Karten ruft der Bot `mcc.equity(..., dead=[...])` auf. Kennt die `mcc`-Version `dead` nicht (`TypeError`), läuft der Aufruf ohne `dead`.
- Die übrigen Entscheidungsregeln (Abschnitt 3) bleiben gleich. Sie arbeiten einfach mit der genaueren Stärke.

### Eigener Evaluator und Simulation

- `evaluate7(cards)` bewertet die beste 5-Karten-Hand aus bis zu 7 Karten als vergleichbare Zahl (Kategorie plus Kicker). Die Lookup-Tabellen für Straßen und Rang-Masken entstehen beim Import.
- `sim_equity(hole, board, opp_known, dead, sims, rng)` ist eine Monte-Carlo-Simulation. Eine bekannte Gegnerkarte bleibt fix, gezogen werden nur die zweite Gegnerkarte und der Rest des Boards. Tote Karten sind ausgeschlossen.
- **Kalibrierung:** `_calibrate_own()` misst beim Start mit 300 Simulationen die Zeit pro `sim_equity`-Simulation (`own_cost`). Dieser Wert steuert die Simulationszahl in `pick()`, `_preflop_strength` und `_equity`.

### Hand-Ende (`on_hand_end`)

Ruft die Engine `on_hand_end(result)` auf, verbucht der Bot dort die Reaktion auf seine letzte Flop- oder Turn-Bet. Es zählt als Fold, wenn es keinen Showdown gab und `delta > 0` ist. Ohne diesen Aufruf zählt `_start_hand` beim Beginn der nächsten Hand eine offene Bet als Fold, wie bisher.

## 5. Zeitmanagement

- **Kontostand:** Liefert die Plattform `clock_ms` im `state`, nimmt `bank_left(state)` direkt diesen Wert. Er ist maßgeblich, weil ihn die Plattform selbst führt. Sonst rechnet der Bot selbst: `0.500 s + 0.015 s × Deals − verbraucht`. Jede neue Hand erhöht `deals`. Jeder `act`- und `pick`-Aufruf wird vollständig gemessen und abgezogen.
- **Hand-Erkennung:** Über `state["hand"]`, wenn vorhanden. Sonst an neuen Hole Cards bzw. einem kürzeren Board.
- **Kalibrierung beim Start:** `_calibrate()` und `_calibrate_own()` laufen in `Bot()`, ebenso `_rank_values()`. Diese Zeit zählt nicht zum Konto, es gilt das 5-s-Start-Limit. Die Funktion wärmt `mcc` auf und misst die Zeit pro `mcc.equity`-Simulation auf der Plattform-Hardware. Schlägt das fehl, gilt 0.1 ms pro Simulation.
- **Pacing über die Hälfte (`_budget`):** Der Bot erwartet `deals_per_half` = 20 Deals pro Hälfte. Hat er mehr gesehen, gilt er als im Settlement mit 50 Deals. Daraus folgen:
  - `deals_left = erwartete Deals − gesehene Deals + 1`
  - `künftiges Konto = bank_left − 150 ms Reserve + 15 ms × (deals_left − 1)`
  - `Budget = min(25 ms, künftiges Konto / (deals_left × decisions_per_deal))`

  Das Konto wird also gleichmäßig auf die restlichen Entscheidungen verteilt, statt früh verbraucht zu werden.
- **Adaptive Simulationen:** `sims = Budget / (Kosten pro Simulation × 1.3)`, höchstens 400. Bei `mcc.equity` passt der Bot die Kostenschätzung nach jedem Aufruf gleitend an, mit 70 % alt und 30 % neu. Für `sim_equity` gilt der kalibrierte `own_cost`.
- **Notfallmodus `quick_strength`:** Sind weniger als 40 Simulationen bezahlbar, schätzt der Bot die Stärke ohne Simulation aus der Handkategorie. Er zählt nur, was die eigenen Karten zum Board beitragen. Ein Top-Pair ist besser als ein kleineres Paar. Spielt nur das Board, entscheiden die High Cards.
- **Warum maximal 25 ms:** Das harte Limit liegt bei 100 ms pro Entscheidung, aber das Konto reicht über 20 Deals nur für etwa 40 ms pro Deal. Eine Hand hat oft 3–6 Entscheidungen. 25 ms als Obergrenze plus 150 ms Reserve verhindern, dass das Konto leerläuft. Dann würde der Bot den Rest der Hälfte nur noch checken oder folden.

## 6. Gegnermodell

Das Gegnermodell (`OpponentModel`) lebt nur **eine Hälfte**. Jede Hälfte startet einen neuen Prozess und ein neues `Bot()`.

| Größe | Wie gemessen | Wirkung |
|---|---|---|
| `fold_rate` = `folds / bets_faced` | Nach unserer Flop- oder Turn-Bet (ohne All-in): Geht es auf die nächste Straße oder müssen wir callen, hat er gecallt bzw. geraist. Das Hand-Ende wertet `on_hand_end` aus (Fold = kein Showdown und `delta > 0`). Ohne diesen Aufruf gilt eine neue Hand nach unserer Bet als Fold. | Bluff-Häufigkeit × 0.4 bei < 30 %, × 1.4 bei > 55 % |
| `aggression` = `aggressions / chances` | Bei jeder unserer Postflop-Entscheidungen: Mussten wir einen Einsatz callen? | Bereinigte Stärke beim Callen +0.05 bei > 0.5 (Gegner blufft eher), −0.05 bei < 0.2 (Gegner setzt nur mit Hand) |

Beide Werte gelten erst ab **15 Beobachtungen** (`opp_min_samples`). Vorher spielt der Bot die Grundstrategie.

`HandMemory` merkt sich pro Hand, auf welchen Straßen der Gegner gesetzt bzw. wir erhöht haben und ob wir Preflop-Aggressor waren. Eine neue Hand erkennt der Bot an neuen Hole Cards oder an einem kürzeren Board.

## 7. Plattform-Regeln, die der Code einhält

| Regel | Umsetzung |
|---|---|
| Python 3.12, **eine Datei ≤ 1 MB**, Klasse `Bot` | `bot.py`, eine Datei, wenige zehn KB |
| Nur Standardbibliothek, numpy, phevaluator, `mcc` | Importiert nur `random`, `time`, `typing`, `__future__` und `mcc` |
| **100 ms pro Entscheidung** | Eigenes Limit 25 ms pro Entscheidung |
| **Zeitkonto** 500 ms + 15 ms pro Deal pro Hälfte | Eigene Kontoführung, Reserve, Notfallmodus (Abschnitt 5) |
| 5 s Start (nicht aufs Konto) | Kalibrierung in `Bot()` |
| 512 MB Speicher | Nur kleine Tabellen (8.192 Einträge für Straßen), kein Cache-Wachstum |
| Fehler → Plattform checkt oder foldet | `_safe` und `_fallback`: keine illegale oder fehlende Antwort |
| Neues `Bot()` pro Hälfte | Gegnermodell und Konto starten jedes Mal bei null |
| Rundenspezifische Felder verschwinden wieder | Pflichtfelder sind nur die dokumentierten (`hole`, `board`, `pot`, `opp_street_bet`, `to_call`, `legal`, `min_raise`, `max_raise`). Bazaar-Felder (`market`, `opp_pick`, `clash`) und Plattformfelder (`clock_ms`, `hand`) liest der Bot nur mit `state.get(...)` |
| Weitere Plattformfelder | `clock_ms` (Zeitkonto) und `hand` (Hand-Nummer) werden genutzt. `history`, `my_stack`, `my_street_bet`, `button` und `variant` stehen bereit, sind aber noch ungenutzt (Abschnitt 10) |
| Bazaar: `pick()` muss 0..2 liefern | `pick()` gibt bei Fehlern oder ungültigen Werten immer `0` zurück |
| Keine fremden Dateien, kein Netz | Keine Datei- oder Netzwerkzugriffe |

## 8. CONFIG-Tabelle

| Key | Bedeutung | Wert | Tuning-Richtung |
|---|---|---|---|
| `big_blind` | Größe des Big Blinds in Chips | 2 | An die Rundenregel anpassen, falls sich die Blinds ändern |
| `bank_start` | Start-Zeitkonto pro Hälfte (s) | 0.500 | Nur ändern, wenn die Plattform-Regel sich ändert |
| `bank_per_deal` | Konto-Zuwachs pro Deal (s) | 0.015 | wie oben |
| `bank_reserve` | Nie verplanter Teil des Kontos (s) | 0.150 | ↑ bei Zeitfehlern, ↓ für mehr Simulationen |
| `max_decision` | Eigenes Limit pro Entscheidung (s) | 0.025 | ↓ bei Zeitfehlern; ↑ nur, wenn das Konto am Ende der Hälfte voll übrig bleibt |
| `deals_per_half` | Erwartete Deals pro Hälfte für das Pacing (Settlement: 50) | 20 | An die Plattform anpassen, falls sich die Hälftenlänge ändert |
| `decisions_per_deal` | Geschätzte eigene Entscheidungen pro Deal (inkl. `pick`) | 3 | ↑ spart Zeit (vorsichtiger), ↓ mehr Simulationen pro Entscheidung |
| `min_sims` | Darunter Notfallmodus statt Simulation | 40 | ↑ für ruhigere Equity, ↓ für seltener Notfallmodus |
| `max_sims` | Obergrenze Simulationen | 400 | ↑ nur bei schnellem `mcc` |
| `pre_open_raise` | SB first in: Raise ab Stärke | 0.57 | ↓ aggressiver, ↑ tighter |
| `pre_open_mix` | Untergrenze des Mix-Raise-Bereichs | 0.50 | ↓ mehr gemischte Raises |
| `pre_open_mix_freq` | Raise-Anteil im Mix-Bereich | 0.35 | ↑ aggressiver |
| `pre_open_play` | SB first in: Limp/Call ab | 0.40 | ↓ weiter, ↑ tighter (bei Verlusten aus dem SB) |
| `pre_iso_raise` | BB nach Limp: Raise ab | 0.60 | ↓ gegen viel-limpende Gegner |
| `pre_iso_bluff_freq` | BB nach Limp: Bluff-Raise-Anteil (0.45–0.55) | 0.12 | ↑ gegen passive Gegner |
| `pre_3bet` | Gegen Raise: Re-Raise ab | 0.67 | ↓ gegen Viel-Raiser |
| `pre_3bet_bluff_freq` | Bluff-3-Bet-Anteil (0.55–0.60) | 0.08 | ↑ gegen Gegner, die auf 3-Bets oft folden |
| `pre_call_margin` | Gegen Raise: Call, wenn Stärke > Pot-Odds + Marge | 0.03 | ↑ tighter gegen starke Raiser |
| `pre_open_size_bb` | Open-Raise-Größe in BB | 3.0 | 2.5–3.5 testen |
| `pre_iso_size_bb` | Raise-Größe über einem Limp in BB | 4.0 | 3–5 testen |
| `pre_3bet_mult` | Re-Raise auf × Gegner-Einsatz | 3.0 | 2.5–3.5 |
| `post_strong` | Grenze „stark“ (bereinigte Stärke) | 0.80 | ↓ mehr Value-Bets |
| `post_good` | Grenze „gut“ | 0.65 | ↓ mehr Value-Bets |
| `post_medium` | Grenze „mittel“ | 0.45 | ↑ mehr Pot-Kontrolle |
| `board_only_penalty` | Abzug pro Gefahrenstufe, wenn nur das Board spielt | 0.10 | ↑ vorsichtiger auf gefährlichen Boards |
| `facing_bet_range_discount` | Abzug × (Einsatz/Pot) gegen Einsätze | 0.12 | ↑ gegen Gegner, die nur mit Hand setzen; ↓ gegen Bluffer |
| `human_allin_penalty` | Zusätzlicher Abzug gegen große Einsätze bei Gefahr ohne eigenen Beitrag | 0.10 | ↓ gegen Bots, die viel shoven |
| `bluff_base` | Bluff-Anteil Turn/River (schwach, checked to) | 0.15 | ↑ gegen Folder, ↓ gegen Calling Stations |
| `cbet_bluff` | Flop-Bluff-Anteil als Preflop-Aggressor | 0.40 | wie oben |
| `scare_bluff_bonus` | Bonus bei Schreckkarte nach durchgecheckter Straße | 0.25 | ↑ gegen vorsichtige Gegner |
| `semi_bluff_raise` | Flop-Semi-Bluff-Raise-Anteil gegen Einsatz | 0.08 | ↑ aggressiver |
| `call_margin` | Postflop: Call, wenn bereinigte Stärke > Pot-Odds + Marge | 0.03 | ↑ tighter, ↓ looser |
| `opp_min_samples` | Beobachtungen, bevor das Gegnermodell greift | 15 | ↓ schnellere Anpassung (mehr Rauschen) |

## 9. Testergebnisse (lokale Test-Engine)

> Die Zahlen stammen aus `competition/local_test/`. Dort sind `mcc` und die Engine **lokal nachgebaut** (nach den Regeln und dem Starter-Code). Geschwindigkeit und Details der echten Plattform können abweichen. Maßgeblich sind die Tests auf der Plattform. Auf der Plattform zählt jedes Ergebnis höchstens ±150 BB/100.

Format wie auf der Plattform: Hälften à 20 Deals mit neuem `Bot()`, zweite Hälfte mit getauschten Plätzen und Karten, Zeitkonto 500 ms + 15 ms pro Deal, 100 ms pro Antwort, 100 Chips Stack, Blinds 1/2. Je 2.000 Hände.

**Bazaar (Runde 1)**

| Gegner | BB/100 | ±95 % | Fehler | ms Ø / max | Konto min |
|---|---|---|---|---|---|
| Example-Bot aus den Regeln | +324 | 52 | 0 | 4,4 / 34 | 277 ms |
| Calling Station | +655 | 77 | 0 | 4,5 / 29 | 304 ms |
| Zufall | +542 | 90 | 0 | 5,6 / 37 | 318 ms |
| Maniac | +931 | 126 | 0 | 4,7 / 33 | 208 ms |
| Unser Bot gegen sich selbst | +1 | 35 | 0 | 4,7 / 29 | 308 ms |

Unser `pick()` gegen den einfachen Pick aus dem Regel-Beispiel, sonst identischer Bot (3.000 Hände): **+23 ± 30 BB/100**. Positiv, aber noch nicht signifikant.

**Plain-Regeln**

| Gegner | BB/100 | ±95 % | Fehler |
|---|---|---|---|
| Starter-Bot | +46 bis +65 | ~20 | 0 |
| Starter-Bot, `mcc` 5× langsamer | +54 | 25 | 0 (Konto min 177 ms) |
| Unser Bot ohne Board-Merkmale gegen Starter | +48 (statt +65) | 19 | 0 |

Fuzz-Tests: 20.000 zufällige Plain-Zustände und 4.000 Bazaar-Hände mit `pick()`, 0 illegale Antworten, max. 36 ms pro Entscheidung.

## 10. Wie wir weiterbauen

1. **Auf der Plattform gegen die House-Bots testen:** 100-Deal-Tests vor jeder Abgabe. Im Bot-Log Fehler und Zeitverbrauch prüfen. Danach die CONFIG-Werte in Abschnitt 8 einzeln verschieben.
2. **Neue Rundenregeln:** Die Regel erscheint zu Rundenbeginn. Je nach Art der Änderung an diesen Stellen ansetzen:
   - Blinds oder Stacks → `big_blind` und die BB-Größen in `CONFIG`
   - neue `state`-Felder → mit `state.get(...)` in `_preflop`/`_postflop` auswerten
   - andere Aktionen oder Grenzen → `_raise_to` und `_safe`
   - geänderte Zeitregeln → `bank_*` und `max_decision`
3. **Position:** Der Bot kennt die Position implizit (SB handelt preflop zuerst). Postflop sind getrennte Ranges und Bluff-Frequenzen für in Position und out of Position ein offensichtlicher nächster Schritt.
4. **Bessere Einsatzgrößen:** Board-abhängige Größen (klein auf trockenen, groß auf nassen Boards), Overbets mit Nuts und polarisierten Bluffs.
5. **Schnellere Equity:**
   - numpy-vektorisierte Simulation statt `mcc.equity`
   - `phevaluator` für exakte River-Equity (alle 990 Gegnerhände)
   - beides spart Zeitkonto, das dann in mehr Simulationen fließen kann
6. **Gegnermodell stärker nutzen:**
   - VPIP und Preflop-Raise-Anteil messen und daraus Open-Ranges und 3-Bet-Frequenzen anpassen
   - Showdown-Informationen auswerten, falls die Engine sie liefert
   - stärker ausnutzen, wenn die Daten eindeutig sind (das Ergebnis ist pro Gegner auf ±150 bb/100 begrenzt, Verluste zu vermeiden zählt also mehr als hohe Siege)
7. **Neue Plattformfelder nutzen:** `button` für Positions-Ranges, `history` für die genaue Aktionsfolge (statt der Rekonstruktion in `HandMemory`), `my_stack`/`my_street_bet` für eine sauberere Stack-Rechnung und `variant` zur Erkennung der Rundenregel.
8. **Bazaar verfeinern:** Clash-Wert genauer modellieren (tote Marktkarten berücksichtigen), Gegnermodell für die Wahl lernen (welche Karte nimmt dieser Gegner wirklich?), eigene Wahl leicht mischen, damit sie schwer vorherzusagen ist.
9. **MCCFR weiterverwenden:** Kleine, destillierte Tabellen aus `mini_holdem/` passen ins 1-MB-Limit, z. B. Preflop-Charts oder Bluff- und Call-Frequenzen pro Board-Typ.
