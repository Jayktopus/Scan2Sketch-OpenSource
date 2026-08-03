# Scan2Sketch

Scan2Sketch ist ein quelloffenes FreeCAD-Add-on, das kalibrierte
Flachbettscans flacher Bauteile in bearbeitbare und geprüfte
Sketcher-Geometrie umwandelt. Optional entsteht daraus ein Part-Design-Pad mit
einer ausdrücklich eingegebenen Höhe.

> **Beta-Software:** Kritische Maße und das endgültige FreeCAD-Modell müssen
> vor der Fertigung kontrolliert werden.

## Wichtigste Funktionen

- PNG-, JPEG- und TIFF-Import mit DPI-Metadaten und Scannerkalibrierung
- hybride OpenCV-/SAM-/Light-HQ-SAM-Erkennung mit OpenCV-Rückfallmodus
- lokale Materialkantenverfeinerung in Originalauflösung
- auswählbare Bauteile, Löcher und farbcodierte Smart-Segmente
- geführte Korrektur sowie ein erweiterter Werkzeugbereich
- Geraden, Kreise, Bögen und stetigkeitsbewusste B-Splines
- Nachzeichnen der Materialkante, Maskenwerkzeuge, Undo/Redo und Maßband
- Topologieprüfung vor der echten `Sketcher::SketchObject`-Erzeugung
- optionales XY-Spiel und `PartDesign::Pad`
- deutsche und englische Oberfläche
- ausschließlich lokale Verarbeitung durch Scan2Sketch

Scan2Sketch rekonstruiert eine 2D-Silhouette. Verdeckte Geometrie oder die Höhe
eines Bauteils werden nicht aus einem einzelnen Scan erfunden.

## Installation

Primär unterstützt wird **Windows mit FreeCAD 1.1.1**. macOS-Unterstützung ist
als Beta verfügbar: Der OpenCV-Ablauf wurde auf Apple Silicon getestet, der
optionale SAM-/Light-HQ-SAM-Vollmodus gilt dort noch als experimentell. Die
Anleitungen stehen in [INSTALL_DE.md](INSTALL_DE.md) für Windows und
[INSTALL_MACOS.md](INSTALL_MACOS.md) für macOS. Die Installation bleibt im
FreeCAD-Benutzerordner und verändert weder FreeCAD-Systemdateien noch die
globale Python-Installation.

Deinstallation: [UNINSTALL_DE.md](UNINSTALL_DE.md).

## Empfohlener Scanablauf

Empfohlen wird NAPS2 mit WIA- oder TWAIN-Treiber und verlustfreiem PNG. Soweit
möglich automatische Schärfung abschalten. 600 dpi eignen sich für normale
Bauteile, 1200 dpi für kleine kritische Merkmale. Jede verwendete DPI-Stufe
muss in Scan2Sketch kalibriert werden. Das Bauteil flach auflegen und wichtige
Maße zusätzlich mit einer Schieblehre prüfen.

## Mitwirken und Lizenz

Tests und Entwicklungsaufbau stehen in
[docs/development_setup.md](docs/development_setup.md). Hinweise zum Mitwirken:
[CONTRIBUTING.md](CONTRIBUTING.md).

Scan2Sketch steht unter der [GNU GPL v3 oder neuer](LICENSE). Die GPL erlaubt
Nutzung, Veränderung, Weitergabe und auch kommerzielle Nutzung; bei der
Weitergabe abgeleiteter Versionen müssen der zugehörige Quellcode und die
GPL-Freiheiten erhalten bleiben. Hinweise zu Fremdkomponenten stehen in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
