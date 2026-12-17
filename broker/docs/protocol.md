# VSIX <-> broker protocol (version 1)

*16.12.26 | Agreement for implementing the VSIX client. Reference implementation of the server side: `mcp_ssms_broker/registry.py`; simulated client: `tests/fake_ssms.py`.*

## Transport
- Windows named pipe `\\.\pipe\mcp-ssms-<user>` (name from `config.json` -> `pipeName`, `{user}` = `Environment.UserName`). The broker and SSMS must run under the same user.
- Framing: one line = one JSON object, UTF-8, terminated by `\n`. Pipe in byte mode (`PipeTransmissionMode.Byte`), `NamedPipeClientStream(".", name, InOut, Asynchronous)`.
- The VSIX is the client: it connects when SSMS starts (or at the first editor); if the broker is not there, it retries (e.g. every 5 s). If the connection is lost, it reconnects and sends a new `hello`.

## Handshake
VSIX -> broker, right after connecting:
```json
{"type":"hello","protocol":1,"pid":1234,"ssmsVersion":"22.3.11505.172","extVersion":"0.3.0","title":"<main window title>","label":"<window name, if set>"}
```
broker -> VSIX: `{"type":"welcome","instanceId":"1234","protocol":1}` or `{"type":"error","message":"..."}` followed by closing the connection.

## Requests (broker -> VSIX) and responses
```json
{"type":"request","id":7,"method":"list_tabs","params":{}}
{"type":"response","id":7,"result":{...}}            // success
{"type":"response","id":7,"error":{"code":-1,"message":"..."}}   // error (the message is visible to the MCP client)
```
Run every call on the SSMS UI thread (`sc.Invoke`), except waiting for execution to finish. Requests are independent; several can be in flight at once.

In all methods `tab` is the **id or name of the tab**; `null`/omitted = the active tab. The id should be stable for the lifetime of the tab (e.g. the temporary file name without extension).

| method | params | result |
|---|---|---|
| `info` | `{}` | `{"title","label","tabCount","activeTab":{"name","server","database"}}` (the broker calls it every 5 s for the tray) |
| `list_tabs` | `{}` | `{"tabs":[{"id","name","caption","server","database","login","spid","connected","executing","dirty","active","length"}]}` |
| `get_connection` | `{"tab"}` | `{"tab":"<id>","server","database","login","spid","authType","serverVersion","connected","executing"}` (`database` from `m_connection.Database`) |
| `get_code` | `{"tab"}` | `{"tab","code"}` (`GetEditorText()`) |
| `set_code` | `{"tab","code"}` | `{"ok":true,"length"}` (ITextBuffer edit on the UI thread, does not steal focus) |
| `append_code` | `{"tab","code"}` | `{"ok":true,"length"}` |
| `rename_tab` | `{"tab","name"}` | `{"ok":true}` (`VSFPROPID_OwnerCaption`; empty `name` => `"%2"`) |
| `new_tab` | `{"name","database","code"}` (all optional) | `{"tab":{...as in list_tabs}}` (`File.NewQuery`, then wait for the new document; database selected with `ChangeDatabaseConnection`) |
| `set_database` | `{"tab","database"}` | `{"ok":true,"database"}` |
| `execute` | `{"tab","expectedCode","timeoutMs"}` | `{"finished":bool,"elapsedMs":int,"error":null\|"..."}` |
| `get_results` | `{"tab","maxRows"}` | `{"resultSets":[{"columns":[{"name","type"}],"rows":[[...]],"rowCount":N,"truncated":bool}],"messages":"<Messages text>"}` |
| `cancel_execute` | `{"tab"}` | `{"ok":true}` (`DoCancelExec`/`SyncCancelExecution`) |
| `set_window_title` | `{"title"}` | `{"title":"<full title>","label":"<title>"}` |
| `prompt_window_title` | `{}` | `{"title","label"}`: the VSIX shows an input box (e.g. `Microsoft.VisualBasic.Interaction.InputBox`) in SSMS, the user types the name; triggered by the tray menu |

### Rules for `execute`
- `expectedCode`: if the tab content differs from `expectedCode`, **do not execute** and return an error ("The code in the tab has changed since it was checked"). This closes the gap between the `readonly` check in the broker and the execution.
- Start: `OnExecScript(sc, EventArgs.Empty)` (sender must be non-null). If text is selected in the tab, SSMS executes only the selection; so either clear the selection before executing, or compare `expectedCode` with the whole tab and execute the whole tab.
- Waiting: ~400 ms, then poll `IsExecuting` every 100 ms up to `timeoutMs`. On timeout return `finished:false` (the query keeps running; the broker does not cancel it by itself).
- Read results (`get_results`) from the grid: `GridResultsGrid.GridStorage` (`QEResultSet`): `NumRows()`, `ColumnNames`, `IsCellDataNull`, `GetCellDataAsString` for columns `1..TotalNumberOfColumns-1`. Send NULL values as `null`; numbers may be sent as strings (`GetCellDataAsString`). Several result sets = several `GridControl`s in `m_sqlResultsControl`.

### Main window name (to tell windows apart in the taskbar)
The VSIX should keep the window name as a prefix of the main window title: `"<label> - <original title>"`. SSMS keeps overwriting the title, so the VSIX should set the title again on every change (`DependencyPropertyDescriptor.FromProperty(Window.TitleProperty, typeof(Window)).AddValueChanged(...)` on `Application.Current.MainWindow`, with a recursion guard). An empty `title` removes the prefix. The name is bound to the running process; persisting it across SSMS restarts is not decided yet (see README).

## Events (VSIX -> broker, optional)
`{"type":"event","name":"title","data":"<new window title>"}`: the broker shows it in the tray.

## Starting SSMS from the broker
The broker (tool `start_ssms`, tray) launches `SSMS.exe` (`-S -d -E`, `.sql`) in its own session and sets the environment variable `MCP_SSMS_LABEL`; the VSIX reads it (`WindowTitle.Label`) and applies the window name at startup. The instance is detected by `hello` (pid = pid of the launched process, or a new instance).

`confirm` (broker -> VSIX): params `{title, message, timeoutSeconds}`, result `{approved: bool}`. The VSIX shows a modal Yes/No window (default No) in SSMS; on timeout `approved=false`. The broker uses it for `safety.destructiveInEditor=ask`.

## Registered Servers (VSIX 0.3.5)

`list_registered_servers` (broker -> VSIX): result `{servers:[{name, path, group, server, description, authentication, user, defaultDatabase, savedPassword}]}`. Passwords are never returned.

`new_tab` accepts an additional param `registeredServer` (name, path `group\name`, or server name). The VSIX opens a connected tab via `ScriptFactory.CreateNewBlankScript(ScriptType.Sql, UIConnectionInfo, null)`; `database` is the initial database. A SQL login without a saved password is rejected (SSMS would prompt for it). Before the call the broker checks `registeredServers.allow` and `patterns` (fnmatch on path and name).

`connect_object_explorer` (broker -> VSIX): `{"registeredServer", "trustServerCertificate"}` -> `{"connected":true, "server", "registeredServer", "method"}`. The VSIX builds the same `UIConnectionInfo` and calls a `Connect*` method of the Object Explorer service (`IObjectExplorerService`) that takes it; if none is found, the error lists the available `Connect*` methods. The broker applies the same checks as for `new_tab` with `registeredServer`.

`open_file` (broker -> VSIX, used by the tool `open_file` with `bind=true`): `{"path"}` -> `{"tab":{...}, "file", "bound":true, "alreadyOpen", "modal"?}`. The VSIX opens the file with `DTE.ItemOperations.OpenFile` (SSMS File > Open), so the tab is bound to the file. If the file is already open, that tab is activated and returned. `modal` is set when SSMS shows a window after opening (e.g. a connection dialog). The broker checks `files.allowedDirs`, the size and the destructive-code rule (`safety.destructiveInEditor`) first. Without `bind`, the broker reads the file and sends `new_tab` with the contents (unbound tab).
