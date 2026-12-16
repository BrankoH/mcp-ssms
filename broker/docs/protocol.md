# Protokol VSIX <-> broker (različica 1)

*16.12.26 | Dogovor za implementacijo VSIX odjemalca. Referenčna implementacija strežniške strani: `mcp_ssms_broker/registry.py`, simulirani odjemalec: `tests/fake_ssms.py`.*

## Transport
- Windows named pipe `\\.\pipe\mcp-ssms-<uporabnik>` (ime iz `config.json` -> `pipeName`, `{user}` = `Environment.UserName`). Broker in SSMS morata teči pod istim uporabnikom.
- Okvirji: ena vrstica = en JSON objekt, UTF-8, zaključek `\n`. Pipe v bajtnem načinu (`PipeTransmissionMode.Byte`), `NamedPipeClientStream(".", ime, InOut, Asynchronous)`.
- VSIX je odjemalec: ob zagonu SSMS (ali prvem urejevalniku) se poveže; če brokerja ni, poskuša znova (npr. vsakih 5 s). Ob izgubi povezave jo vzpostavi znova in pošlje nov `hello`.

## Rokovanje
VSIX -> broker, takoj po povezavi:
```json
{"type":"hello","protocol":1,"pid":1234,"ssmsVersion":"22.3.11505.172","extVersion":"0.3.0","title":"<naslov glavnega okna>","label":"<ime okna, če je nastavljeno>"}
```
broker -> VSIX: `{"type":"welcome","instanceId":"1234","protocol":1}` ali `{"type":"error","message":"..."}` in zaprtje.

## Zahteve (broker -> VSIX) in odgovori
```json
{"type":"request","id":7,"method":"list_tabs","params":{}}
{"type":"response","id":7,"result":{...}}            // uspeh
{"type":"response","id":7,"error":{"code":-1,"message":"..."}}   // napaka (sporočilo vidi MCP odjemalec)
```
Vsak klic izvedi na UI niti SSMS (`sc.Invoke`), razen čakanja na konec izvajanja. Zahteve so neodvisne; več jih je lahko v teku hkrati.

`tab` je v vseh metodah **id ali ime taba**; `null`/izpuščen = aktivni tab. Id naj bo stabilen za življenjsko dobo taba (npr. ime začasne datoteke brez končnice).

| metoda | params | result |
|---|---|---|
| `info` | `{}` | `{"title","label","tabCount","activeTab":{"name","server","database"}}` (broker kliče vsakih 5 s za tray) |
| `list_tabs` | `{}` | `{"tabs":[{"id","name","caption","server","database","login","spid","connected","executing","dirty","active","length"}]}` |
| `get_connection` | `{"tab"}` | `{"tab":"<id>","server","database","login","spid","authType","serverVersion","connected","executing"}` (`database` iz `m_connection.Database`) |
| `get_code` | `{"tab"}` | `{"tab","code"}` (`GetEditorText()`) |
| `set_code` | `{"tab","code"}` | `{"ok":true,"length"}` (ITextBuffer edit na UI niti, ne krade fokusa) |
| `append_code` | `{"tab","code"}` | `{"ok":true,"length"}` |
| `rename_tab` | `{"tab","name"}` | `{"ok":true}` (`VSFPROPID_OwnerCaption`; prazen `name` => `"%2"`) |
| `new_tab` | `{"name","database","code"}` (vsi neobvezni) | `{"tab":{...kot v list_tabs}}` (`File.NewQuery`, nato čakaj na nov dokument; izbira baze `ChangeDatabaseConnection`) |
| `set_database` | `{"tab","database"}` | `{"ok":true,"database"}` |
| `execute` | `{"tab","expectedCode","timeoutMs"}` | `{"finished":bool,"elapsedMs":int,"error":null\|"..."}` |
| `get_results` | `{"tab","maxRows"}` | `{"resultSets":[{"columns":[{"name","type"}],"rows":[[...]],"rowCount":N,"truncated":bool}],"messages":"<besedilo Messages>"}` |
| `cancel_execute` | `{"tab"}` | `{"ok":true}` (`DoCancelExec`/`SyncCancelExecution`) |
| `set_window_title` | `{"title"}` | `{"title":"<polni naslov>","label":"<title>"}` |
| `prompt_window_title` | `{}` | `{"title","label"}`: VSIX pokaže vnosno okno (npr. `Microsoft.VisualBasic.Interaction.InputBox`) v SSMS, uporabnik vpiše ime; sproži ga tray menu |

### Pravila za `execute`
- `expectedCode`: če se vsebina taba razlikuje od `expectedCode`, **ne izvajaj** in vrni napako ("Koda v tabu se je spremenila od preverjanja"). To zapre režo med preverjanjem `readonly` v brokerju in izvedbo.
- Zagon: `OnExecScript(sc, EventArgs.Empty)` (sender mora biti ne-null). Če je v tabu izbrano besedilo, SSMS izvede samo izbiro; zato pred izvedbo izbiro počisti ali pa `expectedCode` primerjaj s celim tabom in izvedi cel tab.
- Čakanje: ~400 ms, nato poll `IsExecuting` na 100 ms do `timeoutMs`. Ob preteku vrni `finished:false` (poizvedba teče naprej; broker ne prekliče sam).
- Rezultate (`get_results`) beri z grida: `GridResultsGrid.GridStorage` (`QEResultSet`): `NumRows()`, `ColumnNames`, `IsCellDataNull`, `GetCellDataAsString` za stolpce `1..TotalNumberOfColumns-1`. Vrednosti NULL pošlji kot `null`, številke lahko kot niz (`GetCellDataAsString`). Več result setov = več `GridControl` v `m_sqlResultsControl`.

### Ime glavnega okna (za razlikovanje v opravilni vrstici)
VSIX naj ime okna drži kot predpono naslova glavnega okna: `"<label> - <izvirni naslov>"`. SSMS naslov sproti prepisuje, zato naj VSIX naslov znova nastavi ob vsaki spremembi (`DependencyPropertyDescriptor.FromProperty(Window.TitleProperty, typeof(Window)).AddValueChanged(...)` na `Application.Current.MainWindow`, z zaščito pred rekurzijo). Prazen `title` odstrani predpono. Ime je vezano na tekoči proces; trajno shranjevanje po zagonu SSMS še ni odločeno (glej README).

## Dogodki (VSIX -> broker, neobvezno)
`{"type":"event","name":"title","data":"<novi naslov okna>"}`: broker ga prikaže v tray.

## Zagon SSMS iz brokerja
Broker (orodje `start_ssms`, tray) zažene `SSMS.exe` (`-S -d -E`, `.sql`) v svoji seji in nastavi okoljsko spremenljivko `MCP_SSMS_LABEL`; VSIX jo prebere (`WindowTitle.Label`) in ime okna uveljavi ob zagonu. Instanca se zaznava po `hello` (pid = pid zagnanega procesa ali nova instanca).

`confirm` (broker -> VSIX): params `{title, message, timeoutSeconds}`, result `{approved: bool}`. VSIX pokaže modalno okno Da/Ne (privzeto Ne) v SSMS; ob timeoutu `approved=false`. Uporablja ga broker za `safety.destructiveInEditor=ask`.

## Registered Servers (VSIX 0.3.5)

`list_registered_servers` (broker -> VSIX): result `{servers:[{name, path, group, server, description, authentication, user, defaultDatabase, savedPassword}]}`. Gesla se nikoli ne vrnejo.

`new_tab` sprejme dodatni param `registeredServer` (ime, pot `skupina\ime` ali ime strežnika). VSIX odpre povezan tab prek `ScriptFactory.CreateNewBlankScript(ScriptType.Sql, UIConnectionInfo, null)`; `database` je začetna baza. SQL prijava brez shranjenega gesla se zavrne (SSMS bi zahteval vnos). Broker pred klicem preveri `registeredServers.allow` in `patterns` (fnmatch po poti in imenu).
