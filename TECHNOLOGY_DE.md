# Technologie erklärt

[Kurz erklärt](#kurz-erklärt) · [Detaillierter Ablauf](#detaillierter-ablauf) · [Grenzen](#was-das-system-nicht-behauptet) · [Code-Übersicht](#code-übersicht) · [English](TECHNOLOGY.md)

Scan2Sketch lässt nicht ein einzelnes KI-Modell die endgültige CAD-Geometrie
bestimmen. Mehrere voneinander unabhängige Auswertungen werden verglichen.
Anschließend wird für die eigentliche Messung erneut auf die Originalpixel
zugegriffen. Erst nach einer Geometrieprüfung wird das Ergebnis an FreeCAD
übergeben.

## Kurz erklärt

### Warum mehrere Verfahren zusammenarbeiten

- OpenCV arbeitet deterministisch und in voller Bildauflösung. Schatten oder
  Texturen können jedoch wie eine Bauteilkante aussehen.
- SAM erkennt gut, welches Objekt gemeint ist. Seine Maske ist aber keine
  maßhaltige CAD-Messung.
- Light HQ-SAM erhält oft kleine Strukturen und Ecken besser, bleibt aber ein
  Segmentierungsmodell und kein Messgerät.
- CAD-Anpassung erzeugt saubere Geraden und Kreise, darf jedoch erst nach der
  Auswahl der richtigen Materialkante und Topologie erfolgen.

Deshalb erhält jedes Verfahren eine begrenzte Aufgabe. Kein Einzelergebnis wird
blind übernommen.

```mermaid
flowchart LR
    A["Kalibrierter Scan"] --> B["OpenCV: Bauteil und Kanten in voller Auflösung"]
    B --> C["SAM: semantische Objektmaske"]
    B --> D["Light HQ-SAM: detaillierte Objektmaske"]
    C --> E["Maskenkandidaten bewerten"]
    D --> E
    B --> E
    E --> F["Originalpixel: Materialkante verfeinern"]
    F --> G["Geraden, Kreise, Bögen und B-Splines"]
    G --> H["Visuelle Prüfung und Korrektur"]
    H --> I["Topologie- und FreeCAD-Ausgabeprüfung"]
```

In einfachen Worten:

1. Die Kalibrierung wandelt Pixel in Millimeter um und kann eine gespeicherte
   Scannerverzerrung korrigieren.
2. OpenCV schlägt das Bauteil vor und untersucht seine Kanten in der
   Originalauflösung.
3. SAM und Light HQ-SAM liefern zwei weitere Interpretationen der
   Objektzugehörigkeit.
4. Scan2Sketch bewertet einzelne Masken und mehrere Kombinationen davon.
5. Für die Materialkante wird erneut das unveränderte Originalbild untersucht.
   Das Abstimmungsergebnis der Segmentierer ist nicht die finale CAD-Kontur.
6. Geometrische Kandidaten und alternative Kanten bleiben visuell prüfbar.
7. Nur geschlossene, eindeutige und überschneidungsfreie Geometrie wird an
   FreeCAD übergeben und dort nochmals mit der Vorschau verglichen.

## Detaillierter Ablauf

### 1. Eingabe und Kalibrierung

Der Scan bleibt unverändert. Ein geprüfter `mm_per_pixel`-Wert legt den Maßstab
fest. Kalibrierprofile können zusätzlich Maßstabs- und zweidimensionale
Verzerrungskorrekturen auf die neutrale Geometrie anwenden.

Toleranzen werden möglichst in Millimetern definiert und erst an den Grenzen
der Bildverarbeitung in Pixel umgerechnet. Dadurch bedeutet beispielsweise
0,20 mm bei 300, 600 und 1200 dpi weiterhin dieselbe physische Größe.

### 2. OpenCV-Auswahl und hochauflösende Kanten

OpenCV ermittelt zusammenhängende Kandidaten anhand von Farbe, Kontrast und
Schwellwerten. Ein Klick kann das gewünschte Bauteil wählen; die größte Fläche
ist nur ein Vorschlag. Bounding Box, Schwerpunkt und Fläche begrenzen die
Suche für die anderen Backends.

Mehrere deterministische Schwellwertvarianten werden in Originalauflösung
verglichen. Ihre stabile gemeinsame Kontur wird innerhalb eines begrenzten
physischen Abstands zu sichtbaren Bildkanten verfeinert.

### 3. SAM und Light HQ-SAM

Das ausgewählte Bauteil liefert eine Box und einen robusten positiven Punkt,
der möglichst nicht auf Schatten oder Randpixeln liegt. Negative Punkte können
ausgeschlossene Bereiche kennzeichnen.

SAM und Light HQ-SAM liefern unabhängige Masken. Sie erzeugen weder FreeCAD-
Objekte noch endgültige Maße. Bei CUDA kann die GPU die neuronale Inferenz
berechnen, während ein CPU-Worker parallel die hochauflösende Messanalyse
ausführt. Auf reinen CPU-Systemen bleibt der Ablauf bewusst sequenziell.

### 4. Nachvollziehbare Maskenfusion

Ausgewertet werden:

- jede ursprüngliche Backend-Maske;
- eine Pixelmehrheit;
- die Vereinigungsmenge; und
- die Schnittmenge.

Die Bewertung berücksichtigt Bildkantenübereinstimmung, Einigkeit der Quellen,
erwartete Fläche, Konturkomplexität und Lochanzahl. Sieger und Einzelwerte
bleiben in den Analysemetadaten erhalten. Eine Schutzregel verhindert, dass ein
starker Scannerschatten eine ansonsten übereinstimmende Silhouette allein über
die OpenCV-Maske verschiebt.

Geschlossene oder zum Scannerhintergrund passende Löcher können wiederhergestellt
werden. Winzige gravurähnliche Lücken können gefüllt werden. Die Grenzwerte
werden in physischen Einheiten festgelegt.

### 5. Materialkantenverfeinerung

Die fusionierte Maske legt Topologie und Suchbereich fest. Für unterstützte
Formen untersucht die Messstufe anschließend erneut das Originalbild.

Bei rechteckähnlichen Bauteilen werden an allen vier Seiten Normalprofile auf
mehreren physischen Glättungsskalen abgetastet. Mehrere Kantenbänder bleiben
erhalten und die Seiten werden gemeinsam gewählt. Dadurch werden gegenüberliegende
konsistente Materialkanten gegenüber vier unabhängigen lokalen Maxima bevorzugt.

Bei kreisförmigen Konturen und Löchern entstehen aus radialen Profilen mehrere
Radiuskandidaten. Winkelabdeckung, Skalenstabilität, Kontrast, Profilbreite und
Mittelpunktstabilität fließen in die Bewertung ein. Mehrere plausible Radien
können für die visuelle Auswahl erhalten bleiben.

Eine Materialkante ersetzt die vorherige Kontur nur, wenn die zugehörigen
Akzeptanz- und Konfidenzbedingungen erfüllt sind. Ansonsten bleibt die
prüfbare Kontur erhalten.

### 6. CAD-Geometrie und Benutzerprüfung

Exakte Primitive werden nur bei passenden Residuen und gültiger Topologie
vorgeschlagen:

- regelmäßige Drei-, Vier-, Sechs- und Achtecke;
- vollständige Kreise für Außenkonturen und Löcher;
- Geraden und Kreisbögen; sowie
- B-Splines für verbleibende glatte Abschnitte.

Bildunterstützung und geschätzte Unsicherheit beeinflussen die Rangfolge.
Gegenseitig ausschließende Kandidaten bleiben getrennt und visuell auswählbar.
Maskenwerkzeuge, Materialkanten-Nachzeichnen, segmentweise Neuberechnung,
Maßband und Rückgängig/Wiederholen verändern das neutrale Modell vor der
FreeCAD-Ausgabe.

Glättung und Vereinfachung sind in Millimetern begrenzt und bereits in der
Vorschau sichtbar. Erzeugt die Änderung eine ungültige Topologie, wird sie
verworfen. Nach dem Bestätigen der grünen Kontur gibt es bewusst keine
unsichtbare zweite Vereinfachung.

### 7. Unsicherheit

Die Anzeige kombiniert getrennt geführte Beiträge:

```text
Gesamtunsicherheit² =
    Pixellokalisierung²
  + Kantenlokalisierung²
  + Scannerkalibrierung²
  + Modellwahl²
  + Wiederholbarkeit²
  + optionaler Verzerrungsrest²
  + optionale Referenzmessunsicherheit²
```

Der 95-Prozent-Wert wird derzeit als das Doppelte der kombinierten
Standardunsicherheit ausgegeben. Er ist eine technische Schätzung aus den
vorhandenen Daten und keine Zertifizierung des Scanners.

### 8. Topologie und FreeCAD-Ausgabe

Geprüft werden unter anderem fehlende oder offene Außenkonturen, Null- und
Doppelkanten, Verzweigungen, Selbstüberschneidungen, ungültige Lochhierarchien,
sich schneidende Löcher und ungültige Kreisradien.

Der FreeCAD-Schreiber verwendet echte Sketcher-Geraden, -Kreise, -Bögen und
-B-Splines, sofern das geprüfte neutrale Modell diese enthält. Änderungen am
Dokument laufen in einer Transaktion und werden bei Fehlern zurückgerollt.

Nach der Ausgabe wird kontrolliert, ob die erwartete Anzahl geschlossener
Wires entstanden ist und ob jede Kurve weiterhin durch die in der Vorschau
bestätigten Koordinaten verläuft. Dadurch können FreeCAD-Constraints oder eine
späte Neuanpassung die bestätigte Kontur nicht unbemerkt verändern.

## Rückfallverhalten

- Ohne Modellgewichte bleibt der OpenCV-Ablauf verfügbar.
- Bei unsicherer Primitive bleibt die gemessene Polygonkontur erhalten.
- Bei ungültiger Glättung bleibt die vorherige Geometrie erhalten.
- Scheitert ein optionales Pad, bleibt die gültige Skizze bestehen.
- Nicht validierbare Geometrie wird abgelehnt, statt als scheinbar korrektes
  Profil ausgegeben zu werden.

## Was das System nicht behauptet

- Segmentierungsmasken sind keine maßliche Ground Truth.
- Subpixel-Lokalisierung kann bei Fasen oder Reflexionen nicht entscheiden,
  welche von mehreren sichtbaren Kanten die funktionale Kante ist.
- Ein einzelner Scan enthält keine verdeckte Geometrie, Höhe, Gewindemaße oder
  vollständige 3D-Information.
- Die Unsicherheitsangabe ersetzt keine rückführbare Messung oder Kontrolle
  kritischer Maße mit einer Schieblehre.

Weitere Einzelheiten: [Bekannte Einschränkungen](KNOWN_LIMITATIONS.md).

## Datenschutz und Reproduzierbarkeit

Die Analyse läuft lokal; Scan2Sketch lädt keine Scans hoch. Der externe
Analyseprozess tauscht neutrale JSON-Daten mit dem FreeCAD-Add-on aus, damit
umfangreiche Bildabhängigkeiten von FreeCADs Python-Umgebung getrennt bleiben.
Backend-, Fusions-, Kandidaten- und Unsicherheitsdaten werden für Diagnose und
reproduzierbare Fehlerberichte in den Ergebnis-Metadaten festgehalten.

## Code-Übersicht

| Aufgabe | Hauptimplementierung |
| --- | --- |
| Backend-Schnittstelle | `scan2sketch/core/backends.py` |
| OpenCV-Analyse | `scan2sketch/core/opencv_backend.py` |
| SAM | `scan2sketch/core/sam_backend.py` |
| Light HQ-SAM | `scan2sketch/core/light_hq_sam_backend.py` |
| Hybrid-Orchestrierung | `scan2sketch/core/triple_hybrid_backend.py` |
| Maskenvergleich | `scan2sketch/core/mask_fusion.py` |
| Hochauflösende Kantenstabilität | `opencv_stability.py`, `boundary_refinement.py` |
| Materialkantenhypothesen | `scan2sketch/core/material_edge_optimizer.py` |
| Kandidatenrangfolge | `scan2sketch/core/candidate_ranking.py` |
| Primitive und Vektorisierung | `primitive_fitting.py`, `cad_primitives.py`, `contour_vectorization.py` |
| Messunsicherheit | `scan2sketch/core/measurement_uncertainty.py` |
| Neutrale Topologieprüfung | `scan2sketch/core/validation.py` |
| FreeCAD-Skizzenschreiber | `scan2sketch/freecad/sketch_writer.py` |
| Isolierte Prozessgrenze | `scripts/analyze_hybrid_external.py` |

Änderungen an Entscheidungsregeln sollten einen reproduzierbaren Testfall
enthalten und Auswirkungen auf Maßabweichung, Topologie, Laufzeit und manuelle
Korrekturen dokumentieren.
