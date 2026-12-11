# Rete e sicurezza

- L'applicazione non usa la rete e non invia dati all'esterno.
- `ffprobe` è lanciato con `subprocess.run` e lista di argomenti (mai `shell=True`), con timeout di 15 secondi per file: i nomi di file con caratteri speciali non vengono interpretati dalla shell.
- Nessun file viene mai sovrascritto: prima di ogni spostamento si verifica che la destinazione non esista; l'annullamento applica la stessa regola.
- I link simbolici a cartelle non vengono seguiti durante la scansione.
