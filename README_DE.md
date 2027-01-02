<div align="center">

# Scan2Sketch

**Aus kalibrierten Flachbettscans werden saubere, bearbeitbare FreeCAD-Skizzen.**

[![FreeCAD 1.1](https://img.shields.io/badge/FreeCAD-1.1-0175C2?style=flat-square)](https://www.freecad.org/)
[![Tests](https://img.shields.io/github/actions/workflow/status/Jayktopus/Scan2Sketch-OpenSource/core-tests.yml?branch=main&style=flat-square&label=Tests)](https://github.com/Jayktopus/Scan2Sketch-OpenSource/actions/workflows/core-tests.yml)
[![Lizenz: GPL-3.0-or-later](https://img.shields.io/badge/Lizenz-GPL--3.0--or--later-4C1?style=flat-square)](LICENSE)
[![Öffentliche Beta](https://img.shields.io/badge/Status-öffentliche%20Beta-D97706?style=flat-square)](https://github.com/Jayktopus/Scan2Sketch-OpenSource/releases)

[Installation](#installation) · [Funktionsweise](#so-funktioniert-es) · [Technologie](TECHNOLOGY_DE.md) · [Roadmap](ROADMAP.md) · [Mitwirken](CONTRIBUTING.md) · [English](README.md)

![Scan2Sketch-Demonstration: Scan auswählen, Kontur prüfen, Skizze und Pad erzeugen](media/demo/scan2sketch-demo.gif)

</div>

Scan2Sketch ist ein quelloffenes FreeCAD-Add-on zur Rekonstruktion der
messbaren 2D-Silhouette eines flachen realen Bauteils. Es verbindet
Scannerkalibrierung, Bildverarbeitung und CAD-gerechte Konturanpassung. Vor der
Erzeugung eines echten `Sketcher::SketchObject` wird das Ergebnis geprüft.

> Scan2Sketch ist Beta-Software. Sicherheits- und fertigungsrelevante Maße
> müssen immer am realen Bauteil kontrolliert werden.

## So funktioniert es

1. **Scannen:** Bauteil flach auf das Scannerglas legen und verlustfrei als PNG speichern.
2. **Kalibrieren:** Den Scanner einmal für jede verwendete Auflösung vermessen.
3. **Analysieren:** Gewünschtes Bauteil und Innenkonturen auswählen.
4. **Prüfen:** Farbcodierte Konturen, Messwerte und Geometrievorschläge kontrollieren.
5. **Erzeugen:** Eine geprüfte FreeCAD-Skizze und optional ein gleichmäßiges Pad erstellen.

Das Korrekturfenster bietet einen geführten Ablauf für neue Nutzer und präzise
Einzelwerkzeuge für fortgeschrittene Konturbearbeitung.

Eine verständliche Kurzfassung und die vollständige technische Beschreibung
stehen unter [Technologie erklärt](TECHNOLOGY_DE.md).

## Funktionsumfang

| Bereich | Funktionen |
| --- | --- |
| Eingabe und Maßstab | PNG, JPEG und TIFF; DPI-Metadaten; Zollstock- und Rasterkalibrierung; Messungen in Millimetern |
| Erkennung | Hybrider OpenCV-, SAM- und Light-HQ-SAM-Ablauf mit deterministischem OpenCV-Rückfallmodus |
| Kantenqualität | Materialkantenverfeinerung in Originalauflösung, mehrere Konturkandidaten und Unsicherheitsangaben |
| Geometrie | Geraden, Kreise, Bögen und stetigkeitsbewusste B-Splines; Löcher und farbcodierte Smart-Segmente |
| Korrektur | Geführte Prüfung, Nachzeichnen der Materialkante, Masken, Maßband sowie Rückgängig/Wiederholen |
| FreeCAD-Ausgabe | Topologieprüfung, echte Sketcher-Geometrie, optionales XY-Spiel und `PartDesign::Pad` |
| Datenschutz | Lokale Verarbeitung; Scan2Sketch lädt keine Scans hoch |

Scan2Sketch rekonstruiert eine **2D-Silhouette**. Verdeckte Geometrie,
Funktionsmaße oder die Höhe eines Bauteils werden nicht aus einem einzelnen
Bild abgeleitet. Die aktuellen Grenzen stehen unter
[Bekannte Einschränkungen](KNOWN_LIMITATIONS.md).

## Installation

### Windows

Primär getestet wird Windows mit FreeCAD 1.1.1. Die
[deutsche Windows-Anleitung](INSTALL_DE.md) führt durch die Installation. Das
Add-on bleibt im FreeCAD-Benutzerordner und verändert weder
FreeCAD-Programmdateien noch die globale Python-Installation.

### macOS

macOS-Unterstützung ist im Beta-Stadium. Der OpenCV-Ablauf wurde auf Apple
Silicon getestet; der optionale SAM-/Light-HQ-SAM-Vollmodus ist dort noch
experimentell. Anleitung: [INSTALL_MACOS_DE.md](INSTALL_MACOS_DE.md).

Deinstallation: [UNINSTALL_DE.md](UNINSTALL_DE.md).

## Empfohlene Scan-Einstellungen

Für reproduzierbare Eingaben wird NAPS2 mit dem WIA- oder TWAIN-Treiber des
Scanners empfohlen:

- verlustfrei als PNG speichern;
- automatische Schärfung und Bildverbesserung möglichst abschalten;
- 600 dpi für normale Bauteile oder 1200 dpi für kleine kritische Merkmale;
- jede verwendete DPI-Stufe in Scan2Sketch kalibrieren;
- das Bauteil flach auf das Glas legen; und
- wichtige Maße mit einer Schieblehre kontrollieren.

## Projektstatus

Scan2Sketch ist eine aktive öffentliche Beta. Im Mittelpunkt stehen eine
zuverlässige Installation, Tests mit weiteren Scannern, messbare Konturqualität
und die Vorbereitung für den FreeCAD Addon Manager.

- [Roadmap: Jetzt, Als Nächstes und Ideen](ROADMAP.md)
- [Bekannte Einschränkungen](KNOWN_LIMITATIONS.md)
- [Offene Issues](https://github.com/Jayktopus/Scan2Sketch-OpenSource/issues)
- [Community-Diskussionen](https://github.com/Jayktopus/Scan2Sketch-OpenSource/discussions)

## Mitwirken

Fehlerberichte, lizenzierte Beispielscans, Dokumentationsverbesserungen und
Codebeiträge sind willkommen. Der Einstieg steht in
[CONTRIBUTING.md](CONTRIBUTING.md). Besonders geeignete Aufgaben sind mit
[`good first issue`](https://github.com/Jayktopus/Scan2Sketch-OpenSource/labels/good%20first%20issue)
oder [`help wanted`](https://github.com/Jayktopus/Scan2Sketch-OpenSource/labels/help%20wanted)
markiert.

Gesucht werden Mitwirkende für Konturanpassung, FreeCAD-Integration,
Dokumentation und Tests mit unterschiedlichen Scannern.

## Lizenz

Scan2Sketch ist freie Software unter der [GNU GPL v3 oder neuer](LICENSE).
Fremdbibliotheken und optionale Modellgewichte behalten ihre eigenen Lizenzen;
Einzelheiten stehen in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
