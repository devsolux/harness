# Harness

**Harness optimiert das System, nicht das Modell.**

**Evidenzbasierte Optimierung des Agent-Harness für Claude Code und Codex CLI.**

**Primäres Ziel:** Linux / Python 3.12 · **Lizenz:** Siehe [`LICENSE`](LICENSE) und [`NOTICE`](NOTICE)

**Sprachen:** [English](README.md) · **Deutsch** · [Türkçe](README.TR.md)

> [!IMPORTANT]
> **Release-Status: BLOCKIERT – nicht produktionsreif.** Die native Optimierung für Codex und Claude Code ist durchgängig **implementiert** (Host-Ausführung in der Sandbox, Provider-Gateway mit Credential-Isolation, harte Request-Limits, unabhängige Validierung, an den Digest gebundene Übernahme). Die Host-Treue wurde mit den echten CLIs gegen einen Loopback-Provider geprüft. Hosted CI ist bestanden, einschließlich der Bubblewrap-Sandbox-Tests und eines nativen Live-Starts mit einer Platzhalter-CLI unter Ubuntu 24.04. Eine Live-Abnahme auf einem unterstützten Nicht-Root-Linux-Host mit authentifiziertem Provider steht **noch aus**; Rechteprüfung der Quellen und Veröffentlichung sind offen. Siehe [Release-Gates](docs/RELEASE.md) und [Verifikationsnachweise](docs/VERIFICATION.md).

## Überblick

Harness bewertet die **Anweisungen und Konfiguration rund um einen Coding-Agent**, statt Modellgewichte neu zu trainieren oder den Agent zu ersetzen. Änderungen an der Arbeitsumgebung eines Agents werden **messbar, reproduzierbar und an die Freigabe durch Entwickler gebunden**.

Unterstützte Oberflächen sind `AGENTS.md` und `.agents/skills/<name>/SKILL.md` für Codex sowie `CLAUDE.md` und `.claude/skills/<name>/SKILL.md` für Claude Code, beschränkt auf die von Ihnen aufgeführten Dateien. Harness bewahrt den Forschungskern **Propose–Probe–Compose** und ergänzt eine lokale Python-Laufzeit, gemeinsame Host-Skills, strikte Projektgrenzen, native Host-Ausführung, unabhängige Validierung und ein separates Übernahme-Gate.

### Welchen Mehrwert bietet Harness?

- **Evidenz statt Intuition:** Ein Kandidat wird mit frischen nativen Rollouts und denselben freigegebenen Prüfungen mit der unveränderten Baseline verglichen.
- **Kontrollierte Experimente:** Kandidatendateien, Rollouts und Nachweise bleiben außerhalb Ihres Arbeitsprojekts.
- **Klare Zuständigkeit:** Auswahl ist keine Erlaubnis zur Änderung; nur Sie können eine Übernahme freigeben.
- **Durchgesetzte Limits:** Laufzeit, Sitzungen, Parallelität und Provider-Requests sind harte Limits außerhalb des Modells; Token- und geschätzte Kostenlimits werden zwischen Requests durchgesetzt.
- **Ein Produktkern, zwei Hosts:** Dieselbe Laufzeit und dieselben Skills `setup` / `refine` / `review` steuern Claude Code und Codex CLI.

## Funktionsweise

```text
Entwickler: Projekt + Aufgabe + freigegebene Dateien + Prüfungen + Limits
                           |
           Harness-CLI / Preflight (Sandbox, Host-Binary, Budget, Credential)
                           |
        Bestehender Kern: Baseline -> Propose -> Probe -> Compose -> Select
                           |
     Native Host-Sitzungen (Codex CLI oder Claude Code) in Bubblewrap, ohne Netz
                 |                                   |
     Loopback-Forwarder  -->  Provider-Gateway (hält das Credential,
                              begrenzt Requests, misst Tokens und Kosten)
                           |
     Unabhängige Validierung: frische Baseline- und Kandidaten-Rollouts + Prüfungen
                           |
          Eignung (improved / unchanged / regressed / indeterminate)
                           |
          Exakten Diff prüfen -> explizite Übernahme -> sicheres Rollback
```

Der Forschungskern verantwortet Vorschlag, Probe, Komposition und experimentelle Auswahl. Die Produktschicht verantwortet **Scope-Validierung, Ausführungsrichtlinie, Sandbox und Gateway, Nachweise, Eignung und Übernahme**. Weder das Modell noch ein Plugin-Skill kann Ausgaben autorisieren, den Scope erweitern oder Ihr Live-Projekt ändern.

**Wichtige Unterscheidung:** Bei `k=1` wählt der Kern den einzigen Finalkandidaten trivial aus. Das ist **kein** Verbesserungsnachweis. Geeignet ist ein Kandidat nur, wenn die unabhängige Validierung zeigt, dass alle freigegebenen Prüfungen bestehen, mindestens ein Baseline-Fehler behoben ist, nichts regrediert und die Wiederholungen konsistent sind. Andernfalls meldet Harness **No demonstrated improvement**.

## Funktionsumfang und Release-Status

| Bereich | Stand in diesem Paket | Wichtige Einschränkung |
| --- | --- | --- |
| Python-Laufzeit | Versioniertes Wheel, `harness`-CLI, strukturierte JSON-Fehler | Primäres Ziel Linux / Python 3.12 |
| Native Codex-Optimierung | Implementiert: `refine --allow-model-calls` | Live-Abnahme auf Linux mit Authentifizierung fehlt |
| Native Claude-Code-Optimierung | Implementiert: getrennte Rollout- und Proposer-Profile | Live-Abnahme auf Linux mit Authentifizierung fehlt |
| Provider-Gateway | Credential-Isolation, hartes Request-Limit, Token-/Kostenlimits, Modellbindung | Kosten sind eine Schätzung aus konfigurierten Preisen, kein Abrechnungslimit |
| Host-Treue | Echte CLIs laden Kandidatenanweisungen und Skills (Claude mit seinen Standard-Einstellungsquellen; kein `--setting-sources`-Flag); der Proposer ignoriert das bearbeitete Harness | Geprüft mit Loopback-Provider außerhalb von Bubblewrap und, im Linux-Workspace-Image, darin |
| Bewertung vorhandener Kandidaten | Wiederholte Baseline-/Kandidatenprüfungen | Benötigt eine funktionierende Linux-Sandbox |
| Prüfung und Übernahme | Versiegelte Datensätze, Diff, eingetippter Digest, Backups, Rollback/Recovery | Niemals automatisch |
| Plugin-Paketierung | Ein gemeinsames Skill-Paket, Kataloge für Claude und Codex | Öffentliche Git-Marketplace-Installation ungeprüft |

## Voraussetzungen

- **Python 3.12** unter Linux. Andere Versionen und Plattformen werden nicht produktiv unterstützt.
- Ein installiertes, versionsgleiches Harness-Wheel.
- Für `evaluate` und natives `refine`: ein **Nicht-Root-Linux-Konto** mit funktionierender **Bubblewrap**-Sandbox, die `harness doctor` besteht. Fehlende Isolation schlägt geschlossen fehl; es gibt keinen unsicheren Fallback.
- Unter **macOS** (Apple Silicon oder Intel) oder auf einem Linux-Host ohne Bubblewrap: das **Linux-Workspace-Image** (`make docker-build`, danach `harness-docker` statt `harness`). Es führt die unveränderte Laufzeit mit Bubblewrap auf Ubuntu 24.04 in Docker aus; der Container ersetzt den Linux-Host, er ist keine Sandbox. Siehe [INSTALL.md](docs/INSTALL.md#run-on-macos-or-without-bubblewrap-the-linux-workspace-image).
- Für natives `refine`: eine **root-eigene Systeminstallation** der Host-CLI unter `/usr` oder `/opt` (benutzerschreibbare Installationen wie `~/.local/bin` werden abgelehnt), Ihr **Claude.ai- oder ChatGPT-Abo-Login** (`harness login claude` oder `harness login codex`, der Standard) oder ein Provider-**API-Key**, den Sie im eigenen Terminal exportieren, und ein geprüfter `native`-Konfigurationsabschnitt.
- Die Plugin-Installation installiert **weder** die Python-Laufzeit noch die Host-CLI noch Credentials.

## Schnellstart: Offline-Laufzeit

Prüfen Sie die Artefakte vor der Installation gegen eine **vertrauenswürdige Release-Prüfsumme**:

```bash
sha256sum --check SHA256SUMS
python3.12 -m venv .venv
.venv/bin/python -m pip install dist/harness-*-py3-none-any.whl
.venv/bin/harness --version
.venv/bin/harness doctor --json
.venv/bin/harness demo --mode parallel --k 1 --json
```

`doctor` ist schreibgeschützt und liefert einen Exit-Status ungleich null, wenn native Voraussetzungen fehlen. Die Demo macht keine Modellaufrufe und ändert das aufrufende Projekt nicht. Die Laufzeit hat keine verpflichtenden Python-Abhängigkeiten von Drittanbietern.

## Schnellstart unter macOS: das Linux-Workspace-Image

`evaluate`, natives `refine` und die Übernahme benötigen die Linux-Sandbox, deshalb
lehnt das installierte `harness` sie unter macOS ab. Aus einem Checkout mit laufendem
Docker Desktop:

```bash
make docker-build
make docker-doctor
harness-docker doctor --json
harness-docker login claude   # or: harness-docker login codex
```

`docker-build` baut `harness:1.0.0` (und ein `-dev`-Image für die Testsuite) aus dem
Wheel, das `make dist` gerade erzeugt hat: Ubuntu 24.04 für die Architektur des Hosts
(arm64 oder amd64), System-Bubblewrap und `prlimit` sowie root-eigene Installationen
von Claude Code 2.1.292 und Codex CLI 0.163.0, die die Prüfungen der Laufzeit auf
vertrauenswürdige Executables bestehen. `harness-docker` (wird mit dem Wheel
installiert) führt den unveränderten `harness`-Befehl in diesem Image aus: Es bindet
Projekt, Aufgabe, Konfiguration und Kandidaten unter ihren echten absoluten Pfaden ein
(schreibgeschützt, sofern der Befehl nicht übernimmt oder wiederherstellt), hält den
Laufzustand im benannten Volume `harness-state` und Abo-Logins im Volume `harness-auth`,
übergibt API-Keys nur per Variablenname und nur an `doctor` und `refine` und gibt dem
Container außer für `login` und ein modellaufrufendes `refine` kein Netzwerk. Stellen Sie jedem Befehl der folgenden
Abschnitte `harness-docker` statt `harness` voran; `diff`, `adopt`, `rollback` und
`recover` brauchen zusätzlich `--mount /absolutes/projekt` vor dem Befehl (`:ro`
genügt für `diff`), weil ihr Laufprotokoll und nicht die Kommandozeile das Projekt
benennt. Der Container ersetzt
den Linux-Host: Bubblewrap darin bleibt die Sandbox, und der Docker-Daemon ist auf
dem Host root-äquivalent. Details und Fehlerbehebung: [INSTALL.md](docs/INSTALL.md).

## Arbeit mit einem Projekt

### 1. Konfiguration erzeugen und prüfen

```bash
harness init --project /absolute/project --host codex
harness init --project /absolute/project --host codex --native-model MODEL \
  --output /absolute/work/harness-config.json
```

Der erste Befehl **gibt** eine Offline-Konfiguration aus; der zweite schreibt eine neue Datei mit prüfbarem `native`-Abschnitt und überschreibt niemals eine vorhandene Datei. Beide schlagen das `README.md` der obersten Ebene und jede Datei unter `tests/` als Eingaben vor (die Testdateien auch als `protected_paths`, ohne Symlinks zu folgen) und nennen in `missing_paths` jede vorgeschlagene Eingabe, die nicht existiert; ergänzen Sie jede Quelldatei, die Ihre Prüfungen importieren. Prüfen Sie Aufgabe, die exakten `input_paths`, `editable_paths` und `protected_paths`, die Prüfbefehle, die Wiederholungen und jedes Budgetfeld. `init` schreibt `native.auth_mode: subscription` (für einen Key `--auth-mode api_key` ergänzen). Im Modus `api_key` müssen Sie die **aktuellen Tokenpreise** des Providers und ein `budget.max_estimated_cost_usd` größer null eintragen; solange sie null sind, wird die native Ausführung verweigert. Mit einem Abo dürfen sie null bleiben, weil der Plan die Nutzung misst.

| Feld | Bedeutung |
| --- | --- |
| `budget.max_wall_seconds` | Hartes Zeitlimit für den gesamten Lauf |
| `budget.max_model_calls` | Hartes Provider-Request-Limit, vom Gateway vor dem Weiterleiten gezählt |
| `budget.max_estimated_cost_usd` | Geschätztes Kostenlimit aus beobachteten Tokens und konfigurierten Preisen |
| `budget.max_concurrency` | Hartes Limit gleichzeitiger nativer Sitzungen |
| `native.max_sessions` | Hartes Limit nativer CLI-Sitzungen (Rollouts, Vorschläge, Validierung) |
| `native.max_total_tokens` | Token-Limit, zwischen Requests durchgesetzt |
| `native.auth_mode` | `subscription` (Standard): der von `harness login` gespeicherte Claude.ai- oder ChatGPT-Login, vom Plan gemessen; oder `api_key` |
| `native.credential_env` | Modus `api_key`: Name (nie Wert) der API-Key-Variable: `OPENAI_API_KEY`/`CODEX_API_KEY` (Codex), `ANTHROPIC_API_KEY` (Claude) oder `HARNESS_<NAME>_API_KEY`. Abo-Modus: `CLAUDE_CODE_OAUTH_TOKEN` für Claude, für Codex nicht gesetzt |
| `native.credential_file` | Optionaler absoluter Pfad der Login-Datei (Standard `~/.config/harness/claude-oauth-token`; Codex: `$CODEX_HOME/auth.json`) |
| `protected_paths` | Freigegebene Eingaben (meist die Abnahmetests), die vor jeder Validierungsprüfung wiederhergestellt werden |

Nur explizit aufgeführte Anweisungsdateien sind bearbeitbar. Verzeichnisse, Globs, Symlinks, Geheimnisse, Hooks, MCP-Einstellungen und andere Host-Konfiguration liegen außerhalb der zulässigen Oberfläche. Prüfbefehle sind **Argument-Arrays**, keine Shell-Strings.

### 2. Optimierung nur als Vorschau ausführen

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --dry-run --json
```

Der Dry Run validiert den Scope, zeigt die Sitzungsprognose, jedes durchgesetzte Limit und eine Dimensionierungsübersicht, prüft die freigegebenen Checks vorab gegen den Sandbox-Vertrag und listet Probleme und Hinweise der nativen Bereitschaft. Er macht **keine Modellaufrufe, führt keinen Projektbefehl aus und schreibt keinen Zustand**.

### 3. Native Optimierung ausführen (explizit autorisiert)

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --allow-model-calls --json
```

Melden Sie sich zuvor einmal mit `harness login claude` oder `harness login codex` an (oder exportieren Sie im Modus `api_key` das in `native.credential_env` benannte Credential im eigenen Terminal). Harness führt die unveränderte Baseline, die bestehende Propose–Probe–Compose-Rekursion und Auswahl und anschließend die unabhängige Validierung aus: frische, verschränkte native Rollouts von Baseline und ausgewähltem Kandidaten, jeweils gefolgt von den freigegebenen Prüfungen in einer netzlosen Sandbox. Ohne `--allow-model-calls` läuft nichts, was Ihren Key belastet oder Ihr Abo-Kontingent verbraucht. Das Credential bleibt im Elternprozess; jede Sandbox-Sitzung erhält ein widerrufbares Token. Ein nicht standardmäßiger `native.upstream_base_url` erfordert zusätzlich `--allow-upstream HOST`. Das Live-Projekt wird nicht geschrieben.

### 4. Vorhandenen Kandidaten bewerten

```bash
harness evaluate --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --candidate-dir /absolute/work/candidate --json
```

Dies vergleicht einen bereits vorhandenen Kandidaten mit denselben freigegebenen Prüfungen und ohne Modellaufrufe.

### 5. Prüfen, übernehmen oder zurückrollen

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Übernahme und Rollback zeigen den exakten Diff und verlangen, dass Sie seinen **vollständigen Digest im steuernden Terminal eintippen**. Es gibt keinen `--yes`-Schalter und keine vom Modell gelieferte Autorisierung. Geänderte freigegebene Dateien blockieren die Übernahme; Änderungen an übernommenen Dateien blockieren das Rollback. Unbeteiligte Projektdateien bleiben erhalten. Der Zustand liegt standardmäßig unter `${XDG_STATE_HOME:-~/.local/state}/harness`; verwenden Sie ein gewähltes `--state-dir` konsistent weiter.

## Plugin-Installation für Claude Code und Codex

Das Plugin enthält ein kanonisches Skill-Paket `setup` / `refine` / `review` mit hostspezifischen Manifesten. **Dies sind vorgesehene öffentliche Installationsbefehle, keine Behauptung einer veröffentlichten oder geprüften Freigabe:**

```bash
# Claude Code – nach geprüfter öffentlicher Veröffentlichung
claude plugin marketplace add https://github.com/devsolux/harness
claude plugin install harness@devsolux-harness

# Codex CLI – nach geprüfter öffentlicher Veröffentlichung
codex plugin marketplace add devsolux/harness
codex plugin add harness@devsolux-harness
```

Aus einem Checkout legen `make install-claude-local` / `make install-codex-local` zuerst einen eigenständigen Marketplace außerhalb des Checkouts an (`make stage-marketplace`). Claude Code 2.1.282 lädt ein lokal installiertes Plugin nicht mehr, sobald sein Marketplace-Verzeichnis verschwindet; daher wird der Checkout selbst nie registriert. Beide Hosts luden nachweislich alle drei gemeinsamen Skills; siehe [INSTALL.md](docs/INSTALL.md).

## Sicherheit und Vertrauensgrenzen

- **Freigegebener Scope:** exakte Pfade und argv-Prüfungen; Traversal, Symlinks, nicht unterstützte Oberflächen und geheimnistragende Eingaben werden abgelehnt.
- **Isolation:** Native Sitzungen und Prüfungen laufen in Bubblewrap mit getrennten Namespaces und ohne Netz; ein Worktree oder eine Kopie ist keine Sandbox.
- **Credentials:** werden nie geschrieben, protokolliert oder an die Sandbox übergeben; das Gateway setzt sie upstream ein, und nur gegenüber dem Host des Providers.
- **Limits:** Requests, Sitzungen, Parallelität und Laufzeit sind hart; Tokens und geschätzte Kosten werden zwischen Requests durchgesetzt; eine Kostenschätzung ist kein Abrechnungslimit des Providers.
- **Menschliche Autorität:** Eignung ist von der Übernahme getrennt; die Freigabe ist an den geprüften Diff und die aktuellen Dateien gebunden.
- **Sicheres Fehlschlagen:** Unterbrochene, unvollständige, manipulierte oder nicht prüfbare Nachweise werden nie zu einer Verbesserung.

Lesen Sie das vollständige [Sicherheitsmodell](docs/SECURITY.md) und die [Architektur](docs/ARCHITECTURE.md).

## Entwicklung und Verifikation

```bash
make setup
make check
make test
make test-host
make docker-build docker-test
make dist verify-dist
make release-status
```

`setup` erzeugt `.venv` mit Python 3.12 und den gepinnten Werkzeugen; `check` führt Syntax-, Schema-, Routen-, Link-, Szenario-, Ruff- und Pyright-Prüfungen aus; `test` startet die Kerngruppe in einer isolierten sauberen Quellkopie; `test-host` führt die kostenfreien Treueprüfungen mit den echten CLIs aus; `dist` und `verify-dist` bauen und prüfen Wheel und Sdist; `docker-build` und `docker-test` bauen das Linux-Workspace-Image aus diesem Wheel und führen darin jede Testgruppe aus, einschließlich der nur unter Linux lauffähigen Sandbox-Tests und des Live-Starts einer nativen Sitzung.

**Erfasst auf dem Entwicklungshost dieser Lieferung (macOS arm64, Python 3.12.15):** Kerngruppe 221 ausgeführt, 212 bestanden, 9 umgebungsbedingt übersprungen; Host-Treue 6/6 mit Claude Code 2.1.282 und Codex 0.163.0-alpha.10.2 (API-Key- und Abo-Profile); `make test-all` 227 ausgeführt, 218 bestanden, 9 nur unter Linux ausführbare übersprungen; `make check` 14/14; 85 % Abdeckung der Produktschicht (frühere Revision). Im Linux-Workspace-Image (Docker Desktop, arm64, Claude Code 2.1.292 und Codex 0.163.0): `make docker-test` 228 ausgeführt, 228 bestanden, 0 übersprungen, einschließlich der Bubblewrap-Tests, des Live-Starts einer nativen Sitzung und beider echter CLIs, die in Bubblewrap über das Gateway in beiden Authentifizierungsmodi laufen; `harness-docker evaluate` des mitgelieferten Beispiels meldet `improved`. Exakte Befehle und Grenzen stehen in [VERIFICATION.md](docs/VERIFICATION.md).

**Nicht verifiziert:** Live-Abnahme auf einem unterstützten Nicht-Root-Linux-Host außerhalb der CI, authentifizierter Provider-Verkehr, öffentliche Marketplace-Installation und vollständige Herkunft der Upstream-Quellen. Dies sind Release-Blocker, keine Erfolge.

## Dokumentation und Freigabestatus

| Dokument | Zweck |
| --- | --- |
| [Installation](docs/INSTALL.md) | Laufzeit, native Host-Einrichtung, Plugin-Installation |
| [Architektur](docs/ARCHITECTURE.md) | Komponenten, nativer Datenfluss, Nachweise |
| [Sicherheit](docs/SECURITY.md) | Sandbox, Gateway, Credentials, Limits, Freigabe |
| [Verifikation](docs/VERIFICATION.md) | Erfasste Ergebnisse und ihre Grenzen |
| [Release-Checkliste](docs/RELEASE.md) | Offene Gates und erforderliche Abnahmen |
| [`release-status.json`](release-status.json) | Maschinenlesbarer Release-Status |

**Fazit:** Harness implementiert jetzt native, sandboxierte und budgetbegrenzte Optimierung von Claude-Code- und Codex-Harnesses mit unabhängiger Validierung und freigabegebundener Übernahme. Für die Produktion ist es **BLOCKIERT**, bis Live-Abnahmen unter Linux und mit Authentifizierung erfasst sind.
