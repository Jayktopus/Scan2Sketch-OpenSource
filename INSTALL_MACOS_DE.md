# Scan2Sketch unter macOS installieren (Beta)

Die macOS-Unterstützung ist neuer als die Windows-Version. Die Workbench und
ihre isolierten Hilfslaufzeiten sind auf beiden Plattformen gleich. Bitte
melde macOS-Probleme auf GitHub und füge einen Diagnosebericht bei.

> **Teststatus des vollständigen Vision-Modus:** Der OpenCV-Ablauf, die
> Kalibrierung, die Scan-Analyse und die Erstellung von FreeCAD-Skizzen wurden
> auf Apple Silicon getestet. Die optionale SAM-/Light-HQ-SAM-Installation
> mit `--full-vision` wurde unter macOS noch nicht in gleichem Umfang von Anfang
> bis Ende getestet. Betrachte diesen Modus vorerst als experimentell und gib
> bei Fehlern das Mac-Modell, die macOS-Version und den Diagnosebericht an.

## Voraussetzungen

- Apple Silicon: macOS 13 oder neuer; Intel: macOS 14 oder neuer
- FreeCAD 1.1.1 in `/Applications` installiert (das offizielle `.app`-Paket)
- Internetzugang während der Einrichtung
- mehrere Gigabyte freier Speicherplatz für die optionalen Vision-Modelle

Intel-Macs unterstützen nur den schlanken OpenCV-Modus: PyTorch veröffentlicht
keine Builds mehr für Intel-macOS. Die optionale `--full-vision`-Laufzeit
benötigt daher einen Mac mit Apple Silicon.

Scan2Sketch verändert das FreeCAD-Anwendungspaket nicht. Das Add-on und alle
Hilfsabhängigkeiten werden nur für den aktuellen Benutzer installiert.

## Empfohlene Installation aus dem Quellcode

1. Auf GitHub **Code → Download ZIP** wählen und das Archiv vollständig in
   einen normalen Ordner entpacken.
2. FreeCAD vollständig beenden.
3. Terminal im entpackten Ordner öffnen.
4. Die vollständige portable CPU-Installation ausführen (unter macOS derzeit
   experimentell):

   ```bash
   python3 scripts/install_user_addon.py --copy --force --full-vision
   ```

   (CUDA ist unter macOS nicht verfügbar; die CPU-Vision-Pakete werden verwendet.)

5. Das Ende der Einrichtung abwarten. Modelldateien werden aus ihren offiziellen
   Quellen heruntergeladen und per SHA-256 überprüft.
6. FreeCAD starten und die Workbench **Scan2Sketch** auswählen.
7. Bei der ersten Verwendung die Scannerkalibrierung abschließen.

Das Installationsprogramm besteht aus lesbarem Quellcode. Es erstellt isolierte
Umgebungen innerhalb des installierten Add-ons mit dem in FreeCAD enthaltenen
Python und installiert keine globalen Pakete.

Falls das Python von FreeCAD nicht automatisch gefunden wird, kann es explizit
angegeben werden:

```bash
python3 scripts/install_user_addon.py --copy --force --full-vision \
    --freecad-python /Applications/FreeCAD.app/Contents/Resources/bin/python
```

Das Installationsprogramm fragt FreeCAD (über `freecadcmd`) nach dem
Benutzerverzeichnis, das die jeweilige FreeCAD-Version tatsächlich liest. So
werden Aktualisierungen mit geändertem versionsabhängigem Verzeichnisnamen
automatisch berücksichtigt. Um es zu überschreiben, `--user-appdata-dir` mit
dem Verzeichnis angeben, das `App.getUserAppDataDir()` in der Python-Konsole
von FreeCAD ausgibt.

## Schlanker OpenCV-Modus

Um SAM/HQ-SAM wegzulassen und die Installationsgröße zu verringern:

```bash
python3 scripts/install_user_addon.py --copy --force
```

## Empfohlene Scan-Einstellungen

- Digitale Bilder (in macOS enthalten) oder das Programm des Scannerherstellers verwenden
- verlustfreies PNG statt JPEG ausgeben
- 600 dpi für normale Bauteile; 1200 dpi für kleine kritische Details
- automatische Schärfung und Bildverbesserung nach Möglichkeit abschalten
- für jede verwendete DPI-Stufe ein Scan2Sketch-Kalibrierungsprofil erstellen

## Aktualisierung

FreeCAD beenden, die neue Quellcode-Version entpacken und denselben Befehl mit
`--copy --force` erneut ausführen. Im Benutzerprofil gespeicherte
Kalibrierungsprofile bleiben erhalten.

## Deinstallation

```bash
python3 scripts/uninstall_user_addon.py
```

## Diagnose

In FreeCAD **Scan2Sketch → Export diagnostic report** verwenden. Der Bericht
enthält weder Scans noch CAD-Dokumente. Bei einer Problemmeldung den Bericht und
die genauen Schritte zur Reproduktion an ein GitHub-Issue anhängen.
