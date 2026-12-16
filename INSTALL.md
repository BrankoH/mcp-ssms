# Namestitev MCP SSMS na nov računalnik

Zahteve: Windows, SSMS 22, Python 3.10+ (na PATH ali `-Python`), uporabnik, ki dela v SSMS. Za gradnjo VSIX (samo če ga spreminjaš) še VS Build Tools 2022; za samo namestitev je v `dist\SsmsMcp.vsix` že zgrajen paket.

## 1. Kopiraj repozitorij
Kopiraj mapo `mcp-ssms` (ali vsaj `broker\`, `install\`, `dist\`) na računalnik s SSMS. Brez `.env`, `logs\` in `config.json` s starega računalnika.

## 2. Broker
V PowerShellu kot uporabnik, ki dela v SSMS (za požarni zid zaženi kot skrbnik, ali ukaz zaženi posebej):
```powershell
cd <mapa>\mcp-ssms\install
.\Install-Broker.ps1 -AllowFrom 192.168.1.0/24     # omrežje/naslovi, ki smejo na broker
```
Skript: ustvari `%USERPROFILE%\McpSsmsBroker` (kopija brokerja, `.venv`, `config.json`, `.env` z žetonom), registrira opravilo `McpSsmsBroker` (ob prijavi, interaktivna seja, brez skrbniških pravic), doda pravilo požarnega zidu (TCP 8765 samo iz `-AllowFrom`) in zažene broker. Brez interneta: `-WheelsDir <mapa z wheel datotekami>` (`pip download -r requirements.txt -d wheels --only-binary=:all: --platform win_amd64 --python-version <ver>`). Drug port: `-Port`.

Privzeto je izvajanje `readonly`, varovali `blockDestructive` vklopljen, `destructiveInEditor` = `block`. Nastavitve: `config.json` (ikona v opravilni vrstici > Odpri config.json). Ponovni zagon ni potreben.

## 3. Razširitev v SSMS
SSMS zapri (skript ga ne zapira), nato:
```powershell
.\Install-Vsix.ps1            # uporabi dist\SsmsMcp.vsix; -Vsix <pot> za drug paket; -Uninstall za odstranitev
```
Skript uporabi `VSIXInstaller.exe` iz mape SSMS. **VSIX ne odpiraj z dvoklikom**: `.vsix` je povezan z `VSLauncher.exe` (Visual Studio), ki ponudi napačne ciljne različice in izpiše opozorilo o nezdružljivosti. Po namestitvi zaženi SSMS; razširitev se sama poveže z brokerjem (poskus vsakih 5 s). Pri nadgradnji istega paketa ponovi korak.

## 4. Povezava AI agenta (drug računalnik v LANu)
Ikona brokerja v opravilni vrstici > **Kopiraj podatke za povezavo**: URL (`http://IP:8765/mcp`), IP in port, žeton ali vse skupaj (URL, žeton, ukaz `claude mcp add …`) za lepljenje AI agentu. Brez ikone: `.\.venv\Scripts\python.exe -m mcp_ssms_broker --info [--show-token]`.

Žeton je geslo do brokerja: ne objavljaj ga in ga ne dodaj v git (`.env` je izključen; datoteko lahko bere samo uporabnik). Zamenjava (stari žeton takoj preneha veljati, ponovni zagon ni potreben): ikona v opravilni vrstici > **Zamenjaj žeton**, ali `.\.venv\Scripts\python.exe -m mcp_ssms_broker --rotate-token`. Nato novega kopiraj v AI agenta.

Dodatno je zaklenjena tudi lokalna povezava SSMS razširitev <-> broker: broker ustvari skupno skrivnost `%LOCALAPPDATA%\McpSsms\pipe.key`, razširitev jo pošlje ob prijavi, brez nje broker povezavo zavrne (`auth.pipeKey`, privzeto vklopljeno). Razširitev in broker morata teči pod istim uporabnikom Windows.

## Preverjanje
- Ikona v opravilni vrstici kaže število povezanih SSMS (rumena pika = broker teče, še brez SSMS).
- Z drugega računalnika: odjemalec MCP > `list_instances` mora vrniti SSMS.
- Dnevniki: `McpSsmsBroker\logs\broker.log`, revizija ukazov `commands.jsonl`; razširitev: `%LOCALAPPDATA%\McpSsms\vsix-<pid>.log`.

## Posodobitev
Broker: ponovno zaženi `Install-Broker.ps1` (config in žeton ostaneta). Razširitev: `Install-Vsix.ps1` z novim paketom (SSMS zaprt). Gradnja VSIX: `vsix\build.ps1` (rezultat `vsix\out\SsmsMcp.vsix`, kopiraj v `dist\`).

## Namestitev brez Pythona (.exe)

Paket vsebuje `exe\mcp-ssms-broker.exe` (zgrajen s PyInstaller; isti exe je tudi samostojen prilog izdaje):

```powershell
.\install\Install-Broker.ps1 -Exe -AllowFrom 192.168.1.0/24
```

Exe se kopira v `%USERPROFILE%\McpSsmsBroker`, tam ležijo tudi `config.json`, `.env` in `logs\`. Opravilo ob prijavi zažene exe. `Update-McpSsms.ps1` sam ugotovi, da je nameščen exe, in ga nadgradi. Exe ni podpisan; SmartScreen ali protivirusni program lahko opozori, zato preveri SHA256 iz `SHA256SUMS.txt`.
