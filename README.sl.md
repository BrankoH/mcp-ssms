# MCP SSMS

[English](README.md) | Slovenščina

MCP strežnik za **Microsoft SQL Server Management Studio 22**. AI agent (Claude Code, Claude Desktop ali kateri koli MCP odjemalec) lahko prek lokalnega omrežja odpira in poimenuje tabe, bere in piše kodo, izvaja poizvedbe, bere rezultate **neposredno iz grida**, zajema izvedbene načrte in client statistics ter preklaplja bazo, medtem ko ti v istem SSMS delaš naprej. Podpira več hkrati odprtih oken SSMS.

> Status: delujoč, preizkušen na SSMS 22.3 (Windows 10/11). Brez uradne podpore za starejše različice SSMS.

## Zakaj ne samo SQL povezava?

Agent dela v **tvojih** odprtih tabih: vidi isti tab, isto povezavo in iste rezultate kot ti, brez prevzema fokusa. Hkrati ostaja pod nadzorom: izvajanje je izklopljeno ali samo za branje, dokler ga ne vklopiš, destruktivni ukazi se zavrnejo, vsak ukaz se zapiše v revizijski dnevnik.

## Kako deluje

```
MCP odjemalec (LAN) ──HTTP /mcp, Bearer žeton──▶ BROKER (Python, ikona v opravilni vrstici)
                                                    │  named pipe + skupni ključ
                                                    ▼
                                         razširitev (VSIX) v vsakem SSMS 22
```

- **Broker** (`broker/`, Python): MCP strežnik (HTTP, samo LAN), politika izvajanja, varovala, revizija, ikona v opravilni vrstici. Teče v interaktivni seji uporabnika, ki dela v SSMS.
- **Razširitev** (`vsix/`, C#): v procesu SSMS dostopa do tabov, urejevalnika, grida in rezultatov. UI Automation tega ne zmore (grid ni v UIA drevesu, pisanje zahteva fokus), zato je razširitev nujna.
- **Več instanc**: vsak SSMS se prijavi pri brokerju; orodja sprejmejo parameter `instance`.

## Zmožnosti

| Področje | Orodja |
|---|---|
| Instance | `list_instances`, `start_ssms`, `stop_ssms`, `set_window_title`, `get_modal_state`, `dismiss_modal` |
| Tabi | `list_tabs`, `new_tab`, `rename_tab`, `close_tab`, `save_tab`, `open_file` |
| Koda | `get_code`, `set_code`, `append_code` |
| Izvajanje | `execute`, `get_results`, `cancel_execute`, `get_connection`, `set_database` |
| Načrti in statistika | `estimated_plan`, `get_plan`, `get_client_statistics`, `get_execution_options`, `set_execution_options` (ali `execute(include_plan, include_client_statistics)`) |
| Registrirani strežniki | `list_registered_servers`, `new_tab(registered_server=...)` |
| Upravljanje | `get_settings`, `about`, `check_update` |

Rezultati se berejo iz grida SSMS (vsi result seti, tipi stolpcev, NULL, sporočila/Messages), izvedbeni načrt kot XML (`.sqlplan`).

## Namestitev

Zahteve: Windows, SSMS 22, Python 3.10+ (za broker). Paket za namestitev je v [Releases](../../releases) (`McpSsms-<različica>.zip`, vsebuje tudi razširitev `SsmsMcp.vsix`).

```powershell
# 1. broker (kot uporabnik, ki dela v SSMS; omrežje, ki sme na broker, podaš z -AllowFrom)
.\install\Install-Broker.ps1 -AllowFrom 192.168.1.0/24
# 2. razširitev (SSMS mora biti zaprt)
.\install\Install-Vsix.ps1
```

**Brez Pythona?** Izdaja vsebuje tudi samostojni `mcp-ssms-broker.exe` (PyInstaller); namesti ga z `.\install\Install-Broker.ps1 -Exe -AllowFrom ...`. Config, žeton in dnevniki so ob exe. SmartScreen/protivirusni program lahko opozori na nepodpisan exe; preveri ga s `SHA256SUMS.txt`.

`.vsix` ne odpiraj z dvoklikom: odpre ga Visual Studio Launcher, ki izpiše napačno opozorilo o nezdružljivosti. `Install-Vsix.ps1` uporabi namestitvenik iz mape SSMS. Podrobnosti, brezspletna namestitev in odstranitev: [INSTALL.md](INSTALL.md).

## Povezava AI agenta

Ikona brokerja v opravilni vrstici → **Kopiraj podatke za povezavo** (URL, IP:port, žeton ali vse za agenta). Primer za Claude Code:

```bash
claude mcp add --transport http ssms http://<ip-računalnika-s-SSMS>:8765/mcp --header "Authorization: Bearer <žeton>"
```

Splošna nastavitev (JSON):

```json
{"mcpServers": {"ssms": {"type": "http", "url": "http://<ip>:8765/mcp", "headers": {"Authorization": "Bearer <žeton>"}}}}
```

Brez ikone: `python -m mcp_ssms_broker --info [--show-token]`. Žeton zamenjaš v meniju ikone ali z `--rotate-token` (stari takoj preneha veljati).

## Varnostni model

Nastavitve spreminja samo uporabnik z urejanjem `config.json` (prebere se sproti); MCP odjemalec jih ne more spremeniti.

- **Izvajanje (`execute`)**: `off`, `readonly` (privzeto) ali `full`, po potrebi s pravili po strežniku/bazi (`rules`, prvo ujemanje velja).
- **`safety.neverExecute`**: trda blokada F5; nobeno pravilo je ne more obiti.
- **`safety.blockDestructive`** (privzeto vklopljeno): zavrne `DROP`, `TRUNCATE`, `ALTER`, `MERGE`, `DELETE`/`UPDATE` brez `WHERE`, `xp_*`, dinamični `EXEC`, `BACKUP`/`RESTORE`, `DBCC`, `GRANT`/`REVOKE` ipd. v vseh načinih.
- **`safety.destructiveInEditor`**: `block` (privzeto), `ask` (SSMS pokaže okno Da/Ne, ob izteku časa zavrne) ali `allow` za pisanje destruktivne kode v tab.
- **`safety.refuseWhenModal`**: ob odprtem modalnem oknu v SSMS se ukazi ne pošiljajo.
- **Datoteke** (`open_file`, `save_tab`): samo v mapah iz `files.allowedDirs` (privzeto prazno = izklopljeno), samo `.sql`.
- **Registrirani strežniki**: gesla ostanejo v SSMS in se nikoli ne vrnejo; `registeredServers.patterns` omeji, na katere se sme povezati; prepis `TrustServerCertificate` je privzeto prepovedan.
- **Omrežje**: HTTP z Bearer žetonom (`.env`, dostop samo uporabnik), pravilo požarnega zidu samo za izbrano omrežje; povezava SSMS ↔ broker zaščitena s skupnim ključem (`%LOCALAPPDATA%\McpSsms\pipe.key`).
- **Revizija**: `logs/commands.jsonl` beleži vsak ukaz (čas, odjemalec, orodje, parametri, odločitev politike, izid).

> **Pomembno:** preverjanje `readonly` in destruktivnih ukazov analizira besedilo SQL in **ni varnostna meja** (ne analizira procedur po meri). Prava zaščita je SQL prijava z omejenimi pravicami. Broker izpostavljaj samo zaupanja vrednemu omrežju.

## Konfiguracija

`config.json` v mapi brokerja (ustvari se ob prvem zagonu). Najpomembnejše:

| Ključ | Pomen | Privzeto |
|---|---|---|
| `execute` | način izvajanja `off` / `readonly` / `full` | `readonly` |
| `rules` | pravila po strežniku/bazi (`{"server":"*test*","database":"*","execute":"full"}`) | prazno |
| `listen.host` / `listen.port` | naslov in port HTTP | `0.0.0.0` / `8765` |
| `maxRows`, `maxCellChars`, `maxResultChars` | omejitve velikosti rezultatov | 1000 / 4000 / 200000 |
| `safety.*` | varovala (glej zgoraj), `askTimeoutSeconds`, `allowCloseTabs`, `allowDismissModal` | glej `get_settings` |
| `files.allowedDirs` | mape za `open_file` / `save_tab` | `[]` |
| `registeredServers.*` | `allow`, `patterns`, `allowTrustCertificate` | `true`, `["*"]`, `false` |
| `ssms.allowStart` / `allowStop` | zagon/zaustavitev SSMS z brokerjem | `true` |
| `update.repo` | GitHub `owner/repo` za preverjanje posodobitev | `BrankoH/mcp-ssms` |

Trenutne vrednosti vrne orodje `get_settings`.

## Posodabljanje

Nastavi `"update": {"repo": "owner/repo"}`. Orodje `check_update` in meni ikone → **Preveri posodobitve** samo obvestita o novi izdaji. Posodobitev zaženeš sam z `install\Update-McpSsms.ps1`: prenese paket iz Releases, preveri SHA256 iz `SHA256SUMS.txt`, nadgradi broker (config in žeton ostaneta) in, če SSMS ne teče, razširitev. Broker sam nikoli ne nameščava posodobitev.

## Razvoj

```powershell
cd broker
python -m venv .venv; .venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m unittest discover -s tests     # simuliran SSMS: tests/fake_ssms.py
.venv\Scripts\python -m mcp_ssms_broker --no-tray      # zagon v konzoli
```

Razširitev se zgradi na računalniku s SSMS 22 in VS Build Tools 2022 (brez NuGet; reference vzame iz mape SSMS): `vsix\build.ps1` → `vsix\out\SsmsMcp.vsix`. Protokol broker ↔ razširitev: [broker/docs/protocol.md](broker/docs/protocol.md).

Izdaja: `release\Build-Release.ps1` (paket + `SHA256SUMS.txt`), nato `release\Publish-Release.ps1` (potrebuje `gh`). VSIX ni mogoče zgraditi v CI, ker zahteva SSMS, zato izdaje gradi vzdrževalec lokalno; CI poganja samo teste brokerja.

```
broker/    Python broker (mcp_ssms_broker/, tests/, docs/)
vsix/      razširitev za SSMS (C#, src/, build.ps1)
install/   Install-Broker, Install-Vsix, Update-McpSsms
release/   Build-Release, Publish-Release
```

## Znane omejitve

- Samo SSMS 22 (VS 2026 lupina, 64-bit); notranji API-ji SSMS niso javni in se lahko spremenijo.
- Imena tabov in oken se po ponovnem zagonu SSMS ne ohranijo (shranjevanje/obnova seje je načrtovana).
- Če SSMS pokaže modalno okno (npr. prijava), ga mora uporabnik zapreti ali `dismiss_modal` (privzeto izklopljeno).
- Razširitev je nepodpisana.

## Licenca

[GNU General Public License v3.0](LICENSE).
