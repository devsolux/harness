# Harness

**Optimieren Sie das System, nicht das Modell.**

Harness misst, ob eine Änderung an den Anweisungen Ihres Coding-Agents (`CLAUDE.md`,
`AGENTS.md` und Skills) dazu führt, dass **Claude Code** oder **Codex CLI** Prüfungen
zuverlässig besteht, an denen der Agent vorher gescheitert ist. Jeder Kandidat läuft in
einer Sandbox gegen Ihre freigegebenen Tests, und nichts erreicht Ihr Projekt, bevor Sie
den exakten Diff freigeben.

**Sprachen:** [English](README.md) · **Deutsch** · [Türkçe](README.TR.md)

**Version:** 1.0.0 (unveröffentlicht) · **Laufzeit:** Python 3.12 unter Linux oder macOS über Docker · **Lizenz:** [Apache-2.0](LICENSE)

> [!IMPORTANT]
> **Status: funktional vollständig und umfassend getestet; noch nicht veröffentlicht.** Die native Optimierung ist für Claude Code und Codex implementiert. 250 automatisierte Tests bestehen auf macOS (251 im Linux-Workspace-Image), die Hosted CI auf ubuntu-24.04 führt die echte Bubblewrap-Sandbox aus, und Wheel und sdist werden auf beiden Plattformen byte-gleich gebaut. Eine Live-Optimierung mit Claude Code gegen den echten Provider (ein Claude.ai-Abo) hat die Anweisungen eines Testprojekts verbessert und wurde über `harness-docker` auf macOS übernommen und zurückgerollt (ein Container ist kein Release-Nachweis). Vor einem Release offen: die Prüfung der Quellrechte, die Abnahme auf einem unterstützten Nicht-Root-Linux-Host, Live-Läufe mit Codex und im API-Key-Modus gegen einen echten Provider, die Plugin-Installation auf frischen Hosts und die öffentliche Veröffentlichung. Siehe [Release-Gates](docs/RELEASE.md) und [Verifikationsnachweis](docs/VERIFICATION.md).

## Warum Harness

Das Modell ist gegeben: Claude oder GPT können Sie nicht neu trainieren. Was Sie steuern,
ist das System darum herum, also die Anweisungen und Skills, die Ihr Agent in jeder
Sitzung lädt. Die meisten Teams ändern dieses System nach Gefühl: eine Regel ergänzen,
ein- oder zweimal ausprobieren, behalten, wenn es geholfen zu haben scheint. Dieser Beleg
ist anekdotisch. Es ist eine einzelne Stichprobe ohne Vergleichsbasis, die CLI hat sich
womöglich zwischendurch aktualisiert, und persönliche Hooks, MCP-Server und Plugins
beeinflussen das Ergebnis. Wirkungslose Regeln bleiben stehen, und jede Zeile wird in
jeder Sitzung geladen.

Harness macht aus einer solchen Änderung ein kontrolliertes Experiment. Die unveränderte
Baseline und ein Kandidat bearbeiten dieselbe Aufgabe in derselben fixierten Umgebung,
wiederholt, und nach jedem Lauf folgen dieselben deterministischen Prüfungen. Die Antwort
ist entweder eine nachgewiesene Verbesserung mit einem exakten Diff zur Prüfung durch Sie
oder **No demonstrated improvement** (keine nachgewiesene Verbesserung).

### Mit und ohne Harness

| | Ohne Harness | Mit Harness |
| --- | --- | --- |
| Beleg | Ein oder zwei manuelle Versuche | Baseline gegen Kandidat, wiederholt, gleiche Prüfungen |
| Zufall des Modells | Unbemerkt („diesmal hat es geklappt“) | Wiederholungen müssen übereinstimmen, sonst keine Aussage |
| Umgebung | Ihr Alltags-Setup; CLI-Version, Hooks und MCP-Server variieren | Fixierte CLI, leere Konfiguration, kein Netzwerk |
| Sicherheit | Der Agent arbeitet in Ihrem echten Projekt | Eine private Kopie in der Sandbox; Ihr Projekt bleibt bis zur Übernahme unberührt |
| Modellnutzung | Unbegrenzt und nicht erfasst | Harte Limits für Requests, Sitzungen, Tokens und Zeit |
| Wenn nichts hilft | Die Anweisungsdatei wächst trotzdem | Nichts ändert sich, und das Ergebnis sagt es |
| Rückgängig machen | `git revert`, falls man daran denkt | `harness rollback`, gebunden an den angezeigten Diff |
| Was bleibt | Eine Regel mit unbekannter Wirkung | Eine Regel mit Beleg und der Test, der sie definiert |

### Wann sich Harness lohnt

- **Es lohnt sich** bei wiederkehrenden Fehlern des Agents, die ein Test erkennen kann,
  bei Anweisungsdateien, die ein Team teilt, bei Konventionen, die eingehalten werden
  müssen, und wenn viele Sitzungen pro Woche die Kosten eines Laufs amortisieren.
- **Es lohnt sich nicht**, wenn der Agent die Aufgabe bereits löst (dann kann sich nichts
  verbessern, das Ergebnis ist *No demonstrated improvement*), wenn keine
  deterministische Prüfung die Erwartung ausdrücken kann, wenn der Fehler an den
  Fähigkeiten des Modells statt an den Anweisungen liegt, oder bei einmaligen Aufgaben.

## Funktionsweise

```text
You: project + task + approved files + acceptance checks + limits
                           |
        Preflight: sandbox, trusted host CLI, limits, credential, checks
                           |
   Core: baseline -> Propose -> Probe -> Compose -> Select
                           |
   Native sessions (Claude Code or Codex CLI) in Bubblewrap, no network
                 |                                   |
     loopback forwarder  -->  provider gateway (holds the credential,
                              caps requests, meters tokens and cost)
                           |
   Independent validation: fresh baseline and candidate rollouts + approved checks
                           |
   Eligibility: improved / unchanged / regressed / indeterminate
                           |
   You review the exact diff -> explicit adoption -> safe rollback
```

1. **Preflight** verweigert den Start ohne funktionierende Sandbox, vertrauenswürdige
   Host-CLI, vollständige Limits, Zugangsdaten und Prüfungen, die in der Sandbox laufen
   können.
2. **Kern.** Der Propose–Probe–Compose-Kern (`harness/core`) führt die unveränderte
   Baseline aus, lässt den Host Änderungen an den Anweisungen vorschlagen, erprobt und
   kombiniert sie und wählt einen finalen Kandidaten. Bei `k=1` ist diese Auswahl trivial.
3. **Unabhängige Validierung** führt frische, abwechselnde Rollouts von Baseline und
   Kandidat aus; nach jedem Rollout laufen die freigegebenen Prüfungen in einer Sandbox
   ohne Netzwerk.
4. **Eignung.** Ein Kandidat ist nur geeignet, wenn alle freigegebenen Prüfungen für ihn
   bestehen, mindestens ein Fehlschlag der Baseline behoben ist, nichts regressiert und
   die Wiederholungen übereinstimmen. Andernfalls meldet Harness **No demonstrated
   improvement**. Eine Auswahl ist nie ein Beleg für eine Verbesserung.
5. **Übernahme** entscheiden allein Sie: Sie prüfen den exakten Diff und tippen seinen
   Digest in Ihr Terminal. Ein Rollback ist an einen Digest derselben Art gebunden.

Der Kern verantwortet Vorschlag, Erprobung, Kombination und Auswahl. Die Produktschicht
(`harness/project`) verantwortet Scope-Validierung, Sandbox und Gateway, Nachweise,
Eignung und Übernahme. Weder das Modell noch ein Plugin-Skill kann Ausgaben autorisieren,
den Scope erweitern oder Ihr Live-Projekt ändern.

Unterstützte Anweisungsoberflächen, beschränkt auf die Dateien, die Sie aufführen:
`CLAUDE.md` und `.claude/skills/<name>/SKILL.md` für Claude Code; `AGENTS.md` und
`.agents/skills/<name>/SKILL.md` für Codex.

## Modellnutzung und Limits

### Was das Modell nutzt

Nur `harness refine --allow-model-calls` ruft das Modell auf. Alle anderen Befehle
(`login`, `doctor`, `demo`, `init`, `refine --dry-run`, `evaluate`, `inspect`, `diff`,
`adopt`, `rollback`, `recover`) tun das nicht. `harness-docker` leitet einen Befehl nur
in das Linux-Workspace-Image weiter, und der Container erhält außer für `login` und ein
modellaufrufendes `refine` kein Netzwerk, sodass kein anderer Befehl einen Provider
erreichen kann.

### Wie viel ein Lauf verbraucht

Ein Lauf besteht aus einer festen Zahl nativer CLI-Sitzungen, und jede Sitzung kann
mehrere Provider-Requests stellen. Mit `--k 1` und zwei Validierungswiederholungen sind
für einen Lauf 11 Sitzungen vorgesehen (4 Kern-Rollouts, 3 Vorschlagsstufen und
4 Validierungs-Rollouts), höchstens 20, wenn Vorschläge wiederholt werden. Der Dry Run
gibt die genaue Sitzungsprognose für Ihre Konfiguration aus. Tokens prognostiziert er
nicht: Der Verbrauch hängt von Projekt, Aufgabe und Anzahl der Turns ab. Das Ergebnis von
`refine` meldet die verbrauchten Tokens, und die Nachweise des Laufs enthalten die
Aufzeichnungen je Sitzung und je Request.

### Durchgesetzte Limits

`harness init --native-model MODEL` schreibt diese Standardwerte. Prüfen Sie sie vor
jedem Lauf; für einen ersten Lauf setzen Sie sie niedriger.

| Feld | Standard | Bedeutung |
| --- | --- | --- |
| `budget.max_wall_seconds` | 3600 | Harte Zeitgrenze für den gesamten Lauf |
| `budget.max_model_calls` | 400 | Harte Obergrenze für Provider-Requests, vom Gateway vor dem Weiterleiten gezählt |
| `budget.max_concurrency` | 1 | Harte Grenze für gleichzeitige native Sitzungen |
| `native.max_sessions` | 16 | Harte Obergrenze für native CLI-Sitzungen |
| `native.session_timeout_seconds` | 900 | Harte Zeitgrenze je Sitzung |
| `native.max_turns` | 40 | Turn-Grenze je Claude-Code-Sitzung; bemisst für beide Hosts die Request-Prognose |
| `native.max_total_tokens` | 4.000.000 | Vor jedem Request geprüft; zwischengespeicherte Eingabetokens zählen mit, daher kann ein Lauf die Grenze nur um den laufenden Request überschreiten |
| `budget.max_estimated_cost_usd` | 0 | Nur im Modus `api_key`: muss ungleich null sein, zusammen mit aktuellen Token-Preisen |

Die Kostengrenze ist eine Schätzung aus Ihren konfigurierten Preisen, keine
Abrechnungsgrenze des Providers.

`MODEL` ist die vollständige Modell-ID des Providers, die jede Sitzung des Laufs
verwendet; Claude-Code-Aliasse wie `sonnet` werden abgelehnt, weil Claude Code
stattdessen die vollständige ID anfragen würde. Um das Modell zu wechseln, ändern Sie
`native.model` in der Konfiguration (mit einem API-Key zusammen mit den Preisen dieses
Modells) und prüfen Sie die Vorschau erneut.

### Abo oder API-Key

`native.auth_mode` legt fest, wie sich das Gateway authentifiziert:

- **`subscription`** (der Standard, den `init` schreibt) nutzt Ihr Claude.ai-Abo (Pro,
  Max oder Team) oder Ihr ChatGPT-Abo. Es gibt keine Abrechnung pro Token; ein Lauf
  verbraucht Kontingent aus dem Nutzungsfenster Ihres Abos. Ist das Fenster während
  eines Laufs erschöpft, können Sitzungen fehlschlagen oder in ihr Zeitlimit laufen, und
  der Lauf endet dann ohne Ergebnis. Beginnen Sie daher mit frischem Fenster und
  niedrigen Limits.
- **`api_key`** wird vom Provider pro Token abgerechnet. Der Modus verlangt aktuelle
  Token-Preise und ein `budget.max_estimated_cost_usd` ungleich null; der Schlüssel
  bleibt in Ihrem eigenen Terminal und wird von der Konfiguration nur benannt, nie
  gespeichert.

Provider empfehlen für Automatisierung in der Regel API-Keys. Lesen Sie deren
Bedingungen, bevor Sie ein Abo automatisiert nutzen;
[INSTALL.md](docs/INSTALL.md#sign-in-with-a-subscription) fasst sie zusammen.

### Warum es `harness login` gibt

Harness startet die Host-CLI viele Male unbeaufsichtigt in einer isolierten Umgebung,
die Ihre alltägliche Anmeldung (den macOS-Schlüsselbund, `~/.claude`, `~/.codex`)
absichtlich nicht sieht; ein Docker-Container sieht sie überhaupt nicht. Harness braucht
deshalb eigene, dauerhafte Zugangsdaten, die nur das Gateway hält. `harness login` holt
sie über die offizielle Anmeldung des jeweiligen Herstellers und gibt sie nie aus:

```bash
harness login claude
harness login codex
```

- `harness login claude` führt `claude setup-token` aus, einen langlebigen Token, den
  Anthropic für Skripte und CI dokumentiert, und speichert ihn mit den Rechten `0600` in
  `~/.config/harness/claude-oauth-token`.
- `harness login codex` führt `codex login --device-auth` aus; Codex schreibt seine eigene
  `auth.json` unter `${CODEX_HOME:-~/.codex}`, die Harness nur liest.

Eine Anmeldung ruft kein Modell auf. Mit `harness-docker` liegen die Anmeldungen im
Docker-Volume `harness-auth`. Während eines Laufs erhält die CLI in der Sandbox nur ein
widerrufbares Token je Sitzung; das Gateway setzt die echten Zugangsdaten ein, wenn es
einen Request an den Provider weiterleitet.

## Voraussetzungen

- **Python 3.12.** Andere Versionen werden nicht unterstützt.
- **Linux:** ein Nicht-Root-Konto mit funktionierender **Bubblewrap**-Sandbox, die
  `harness doctor` besteht. Fehlende Isolation führt zum sicheren Abbruch; es gibt keinen
  unsicheren Ausweichweg.
- **macOS oder Linux ohne Bubblewrap:** Docker, um das **Linux-Workspace-Image** über
  `harness-docker` auszuführen. Der Container ersetzt einen Linux-Host; Bubblewrap darin
  bleibt die Sandbox.
- **Natives `refine`:** eine root-eigene Systeminstallation der Host-CLI unterhalb von
  `/usr` oder `/opt` (das Workspace-Image bringt eine mit; für Benutzer beschreibbare
  Installationen wie `~/.local/bin` werden abgelehnt), eine Abo-Anmeldung oder ein
  API-Key und ein geprüfter `native`-Abschnitt in der Konfiguration.
- Die Plugin-Installation installiert **weder** die Python-Laufzeit noch eine Host-CLI
  noch Zugangsdaten.

## Installation

### Linux

Prüfen Sie das Wheel gegen eine **vertrauenswürdige Release-Prüfsumme** und
installieren Sie es dann in eine eigene Tool-Umgebung (eine virtuelle
Python-3.12-Umgebung mit `pip install` funktioniert ebenso). `uv` legt `harness` und
`harness-docker` in `~/.local/bin` ab; meldet ein neues Terminal `command not found`,
führen Sie einmal `uv tool update-shell` aus und öffnen Sie ein neues Terminal:

```bash
sha256sum harness-1.0.0-py3-none-any.whl
uv tool install --python 3.12 ./harness-1.0.0-py3-none-any.whl
harness --version
harness doctor --json
harness demo --mode parallel --k 1 --json
```

`doctor` arbeitet nur lesend und liefert einen Status ungleich null, wenn native
Voraussetzungen fehlen. Die Demo ruft kein Modell auf und ändert das aufrufende Projekt
nicht. Die Laufzeit hat keine verpflichtenden Python-Abhängigkeiten von Drittanbietern.

### macOS: das Linux-Workspace-Image

`evaluate`, natives `refine` und die Übernahme brauchen die Linux-Sandbox, deshalb
verweigert das installierte `harness` sie unter macOS. Dasselbe Wheel installiert
`harness-docker`, das ein lokales Linux-Image baut und ausführt; ein Checkout ist nicht
nötig. Bei laufendem Docker Desktop:

```bash
harness-docker build
harness-docker doctor --json
harness-docker login claude   # oder: harness-docker login codex
```

`harness-docker build` baut `harness:1.0.0` für die Architektur des Hosts (arm64 oder
amd64) aus dem installierten Harness: Es prüft jede installierte Datei gegen den
Eintrag des Installers, baut daraus das Wheel neu und installiert es auf Ubuntu 24.04
(per Digest fixiert) mit System-Bubblewrap und `prlimit` sowie root-eigenen
Installationen von Claude Code 2.1.292 und Codex CLI 0.163.0, die die Prüfungen der
Laufzeit für vertrauenswürdige Programme bestehen. Außer diesen fixierten Eingaben
lädt der Build nur Ubuntus eigene Pakete; Harness selbst stammt aus Ihrer
Installation, und das Image wird lokal gebaut und nie veröffentlicht. Führen Sie es nach jedem Upgrade erneut aus: `harness-docker` verweigert
ein Image, das nicht das installierte Harness enthält. In einem Checkout baut
`make docker-build` dasselbe Image aus `dist/`.

`harness-docker` führt den unveränderten Befehl `harness` in diesem Image aus. Es bindet
Projekt, Aufgabe, Konfiguration und Kandidat unter ihren echten absoluten Pfaden ein
(nur lesend, außer der Befehl übernimmt oder stellt wieder her), hält den Laufzustand im
Volume `harness-state` und die Anmeldungen im Volume `harness-auth` und reicht API-Keys
nur über den Variablennamen weiter. Stellen Sie jedem der folgenden Befehle
`harness-docker` statt `harness` voran; `diff`, `adopt`, `rollback` und `recover`
brauchen zusätzlich `--mount /absolute/project` vor dem Befehl (für `diff` genügt
`:ro`). Der Docker-Daemon ist auf dem Host root-äquivalent. Details und Fehlerbehebung:
[INSTALL.md](docs/INSTALL.md#run-on-macos-or-without-bubblewrap-the-linux-workspace-image).

## Verwendung

### 1. Konfiguration erzeugen und prüfen

```bash
harness init --project /absolute/project --host claude
harness init --project /absolute/project --host claude --native-model MODEL \
  --output /absolute/work/harness-config.json
```

Der erste Befehl **gibt** eine Offline-Konfiguration **aus**; der zweite schreibt eine
neue Datei mit einem prüfbaren `native`-Abschnitt und überschreibt nie eine bestehende
Datei. Beide schlagen die oberste `README.md` des Projekts und jede Datei unter `tests/`
als Eingaben vor (die Testdateien zusätzlich als `protected_paths`) und führen jede
vorgeschlagene Eingabe, die nicht existiert, in `missing_paths` auf. Ergänzen Sie jede
Quelldatei, die Ihre Prüfungen importieren, und prüfen Sie die Aufgabe, die exakten
`input_paths`, `editable_paths` und `protected_paths`, die Abnahmebefehle, die
Wiederholungen und jedes Limit. Verwenden Sie `--host codex` für Codex und
`--auth-mode api_key` für einen API-Key.

Bearbeitbar sind nur ausdrücklich aufgeführte Anweisungsdateien. Verzeichniseinträge,
Globs, Symlinks, Geheimnisse, Hooks, MCP-Einstellungen und andere Host-Konfiguration
liegen außerhalb der erlaubten Oberfläche. Validierungsbefehle sind **Argument-Arrays**,
keine Shell-Zeichenketten.

### 2. Vorschau ohne Ausführung

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --dry-run --json
```

Der Dry Run validiert den Scope, gibt die Sitzungsprognose, jedes durchgesetzte Limit
und eine Größenübersicht aus, prüft die freigegebenen Prüfungen vorab gegen den
Sandbox-Vertrag und listet Probleme der nativen Bereitschaft mit Hinweisen auf. Er ruft
**kein Modell auf, führt keinen Projektbefehl aus und schreibt keinen Zustand**.

### 3. Native Optimierung ausführen (ausdrücklich autorisiert)

```bash
harness refine --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --mode parallel --k 1 --allow-model-calls --json
```

Ohne `--allow-model-calls` läuft nichts, das einen Schlüssel belastet oder ein Abo
verbraucht. Ein abweichendes `native.upstream_base_url` erfordert zusätzlich
`--allow-upstream HOST`. Das Live-Projekt wird nicht geschrieben.

### 4. Vorhandenen Kandidaten bewerten

```bash
harness evaluate --project /absolute/project \
  --task-file /absolute/work/task.md \
  --config /absolute/work/harness-config.json \
  --candidate-dir /absolute/work/candidate --json
```

`evaluate` vergleicht einen vorhandenen Anweisungsbaum mit der Baseline und verwendet
dabei nur die freigegebenen Prüfungen. Es führt den Agent **nicht** aus und ruft kein
Modell auf. Es zeigt also, ob die Dateien Prüfungen erfüllen, die sie selbst
untersuchen, nicht, wie sich der Agent mit ihnen verhält.

### 5. Prüfen, übernehmen oder zurückrollen

```bash
harness inspect RUN_ID --json
harness diff RUN_ID --candidate candidate
harness adopt RUN_ID --candidate candidate
harness rollback ADOPTION_ID
```

Übernahme und Rollback zeigen den exakten Diff an und verlangen, dass Sie seinen
**vollständigen Digest im steuernden Terminal** eintippen. Es gibt keinen Schalter
`--yes` und keine Autorisierung durch das Modell. Geänderte freigegebene Dateien
blockieren die Übernahme; Änderungen an übernommenen Dateien blockieren den Rollback;
fremde Projektdateien bleiben erhalten. Der Zustand liegt standardmäßig unter
`${XDG_STATE_HOME:-~/.local/state}/harness`; verwenden Sie ein gewähltes `--state-dir`
durchgehend.

## Einschränkungen

- **Rollout-Agents haben keine Shell.** Claude Code läuft nur mit `Read`, `Edit`,
  `Write`, `Glob`, `Grep` und `Skill`. Die eigene Befehls-Sandbox von Codex kann innerhalb
  von Bubblewrap nicht starten, daher scheitern seine Shell-Befehle sicher. Anweisungen
  zum Ausführen von Befehlen lassen sich in einem Rollout nicht erproben; die
  Abnahmeprüfungen führt Harness selbst aus.
- **Eine Aufgabe pro Lauf.** Ein Kandidat wird an einer Aufgabe und ihren Prüfungen
  validiert, nicht über eine Aufgabensammlung hinweg. Prüfen Sie eine übernommene
  Änderung darauf, wie gut sie verallgemeinert.
- **Nur deterministische Prüfungen.** Was keine Prüfung ausdrücken kann, kann Harness
  nicht belegen. Damit eine Verbesserung möglich ist, muss die Baseline reproduzierbar
  scheitern.
- **Kleine Stichproben.** Zwei bis fünf übereinstimmende Wiederholungen machen
  Schwankungen sichtbar; statistische Gewissheit sind sie nicht. Bei `k=1` gibt es keine
  echte Auswahl.
- **Vorschläge entstehen ohne Kenntnis der Prüfungen**, und zwar absichtlich, damit nicht
  auf den Test selbst hin optimiert wird.
- **Messumgebung.** Die fixierte CLI, die leere Konfiguration und das Fehlen von
  MCP-Servern, Hooks und Plugins machen Läufe vergleichbar, unterscheiden sich aber von
  Ihrem Alltags-Setup.
- **Verhalten der Hersteller-CLIs.** Argumentprofile und Anmeldeabläufe wurden mit
  Claude Code 2.1.282 und 2.1.292 sowie mit Codex 0.163.0-alpha.10.2 und 0.163.0
  geprüft; andere Versionen müssen erneut geprüft werden (`make test-host`,
  `make docker-probe-hosts`).

## Sicherheitsmodell

- **Freigegebener Scope:** exakte Pfade und argv-Prüfungen; Pfad-Traversal, Symlinks,
  nicht unterstützte Oberflächen und Eingaben mit Geheimnissen werden abgelehnt.
- **Isolation:** native Sitzungen und Prüfungen laufen in Bubblewrap mit getrennten
  Namespaces und ohne Netzwerk; ein Worktree oder eine Kopie ist keine Sandbox.
- **Zugangsdaten:** gelangen nie in die Sandbox, in argv, Logs oder Nachweise; das
  Gateway setzt sie erst upstream ein und nur für den Host des Providers.
- **Limits:** Requests, Sitzungen, Parallelität und Laufzeit sind hart begrenzt; Tokens
  und geschätzte Kosten werden zwischen Requests durchgesetzt.
- **Menschliche Entscheidung:** Eignung ist von der Übernahme getrennt; die Freigabe ist
  an den geprüften Diff und die aktuellen Dateien gebunden.
- **Sicheres Scheitern:** unterbrochene, unvollständige, manipulierte oder nicht
  überprüfbare Nachweise werden nie zu einer Verbesserung.

Lesen Sie das vollständige [Sicherheitsmodell](docs/SECURITY.md) und die
[Architektur](docs/ARCHITECTURE.md).

## Plugin für Claude Code und Codex

Das Plugin enthält eine gemeinsame Skill-Payload `setup` / `refine` / `review` mit
Host-spezifischen Manifesten. Das Quell-Repository ist privat: Das Plugin wird aus dem
separaten öffentlichen Repository
[devsolux/harness-plugin](https://github.com/devsolux/harness-plugin) veröffentlicht,
dessen Release `v1.0.0` das Runtime-Wheel und seine `SHA256SUMS` enthält. **Dies sind
die vorgesehenen öffentlichen Installationsbefehle; eine öffentliche Version wurde weder
veröffentlicht noch geprüft:**

```bash
# Claude Code (nach einer geprüften öffentlichen Version)
claude plugin marketplace add https://github.com/devsolux/harness-plugin
claude plugin install harness@devsolux-harness

# Codex CLI (nach einer geprüften öffentlichen Version)
codex plugin marketplace add devsolux/harness-plugin
codex plugin add harness@devsolux-harness
```

`make public-plugin` schreibt den Inhalt dieses Repositorys und seine Release-Dateien
außerhalb des Checkouts und validiert sie. Das öffentliche Repository ändert sich nur mit
einem Release: Jedes Release pusht den Inhalt mit `make public-plugin-push` und
veröffentlicht das Wheel mit `make public-release`. Die Einreichung des Plugins in den
Plugin-Verzeichnissen von Claude und OpenAI ist ein manueller Schritt; siehe
[RELEASE.md](docs/RELEASE.md#marketplace-publication).

Aus einem Checkout richten `make install-claude-local` und `make install-codex-local`
zuerst einen eigenständigen Marketplace außerhalb des Checkouts ein
(`make stage-marketplace`). Beide Hosts haben nachweislich alle drei gemeinsamen Skills
geladen; siehe [INSTALL.md](docs/INSTALL.md#test-the-plugin-from-this-checkout).

## Entwicklung

```bash
make setup
make check
make test-all
make test-host
make docker-build docker-test
make dist verify-dist
make release-status
```

`setup` erzeugt `.venv` mit Python 3.12 und den fixierten Werkzeugen. `check` führt die
Prüfungen für Syntax, Schemas, Routen, Links, Szenarien, Nachweispfade, ruff und pyright
aus. `test-all` führt jede Testgruppe in einer isolierten, sauberen Quellkopie aus,
`test-host` die kostenfreien Treue-Proben mit den echten CLIs. `docker-test` führt jede
Gruppe im Linux-Workspace-Image aus, einschließlich der Linux-spezifischen
Sandbox-Tests. `dist` und `verify-dist` bauen und prüfen Wheel und sdist. Regeln für
Mitwirkende und Agents stehen in [AGENTS.md](AGENTS.md).

### Verifikationsstand

| Prüfung | Zuletzt aufgezeichnetes Ergebnis |
| --- | --- |
| `make check` | 14/14 Prüfungen bestanden |
| `make test-all` (macOS arm64) | 250 ausgeführt, 241 bestanden, 9 Linux-spezifisch übersprungen |
| `make test-host` | 6/6 Treue-Proben mit echten CLIs, beide Hosts und beide Anmeldemodi |
| `make docker-test` (Linux-Workspace-Image) | 251 ausgeführt, 251 bestanden, 0 übersprungen |
| `harness-docker build` (installiertes Wheel, macOS arm64) | Image gebaut; Label identisch mit `make docker-build` |
| Live-Claude-Refine (Claude.ai-Abo, `harness-docker`, macOS arm64) | `improved` und eligible; Übernahme und Rollback mit getipptem Digest |
| Hosted CI (ubuntu-24.04) | Lauf 39450442130: alle drei Jobs bestanden |

Exakte Befehle, Versionen und Zahlen stehen in [VERIFICATION.md](docs/VERIFICATION.md).

## Dokumentation

| Dokument | Inhalt |
| --- | --- |
| [Installation](docs/INSTALL.md) | Laufzeit, Workspace-Image, Anmeldung, Plugin-Installation, Betrieb eines Laufs |
| [Architektur](docs/ARCHITECTURE.md) | Komponenten, nativer Datenfluss, Nachweise |
| [Sicherheit](docs/SECURITY.md) | Sandbox, Gateway, Zugangsdaten, Limits, Freigabe |
| [Verifikation](docs/VERIFICATION.md) | Aufgezeichnete Ergebnisse und Grenzen der Nachweise |
| [Release-Checkliste](docs/RELEASE.md) | Offene Gates und erforderliche Abnahmen |
| [Changelog](CHANGELOG.md) | Änderungen in dieser Version |
| [`release-status.json`](release-status.json) | Maschinenlesbarer Release-Status |

## Lizenz

Harness steht unter der [Apache License 2.0](LICENSE).
