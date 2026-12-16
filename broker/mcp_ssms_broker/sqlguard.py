"""Najboljši-poskus preverjanje, da je SQL samo za branje (način `readonly`).

OPOZORILO: to NI varnostna meja. Prava zaščita je SQL login z omejenimi pravicami.
Pravila: komentarji in nizi se odstranijo; prepovedane ključne besede kjerkoli; EXEC samo za dovoljene
sistemske procedure; vsak stavek se mora začeti z dovoljeno besedo.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FORBIDDEN = {
    "insert", "update", "delete", "merge", "drop", "alter", "create", "truncate", "grant", "revoke", "deny",
    "backup", "restore", "shutdown", "kill", "reconfigure", "dbcc", "into", "openrowset", "opendatasource",
    "openquery", "bulk", "writetext", "updatetext", "rename", "waitfor", "checkpoint", "load", "setuser",
    "revert", "enable", "disable",
}
FIRST_WORDS = {
    "select", "with", "declare", "set", "use", "print", "if", "else", "begin", "end", "while", "try", "catch",
    "return", "break", "continue", "exec", "execute", "go", "throw", "raiserror",
}


@dataclass
class GuardResult:
    ok: bool
    reason: str = ""


def _strip(sql: str) -> str:
    out: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        two = sql[i:i + 2]
        if two == "--":
            j = sql.find("\n", i)
            i = n if j < 0 else j
            out.append(" ")
        elif two == "/*":
            depth, i = 1, i + 2
            while i < n and depth:
                if sql[i:i + 2] == "/*":
                    depth, i = depth + 1, i + 2
                elif sql[i:i + 2] == "*/":
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
            out.append(" ")
        elif c in "'\"":
            q, i = c, i + 1
            while i < n:
                if sql[i] == q:
                    if sql[i + 1:i + 2] == q:
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(" 0 " if q == "'" else " ident ")
        elif c == "[":
            j = i + 1
            while j < n:
                if sql[j] == "]":
                    if sql[j + 1:j + 2] == "]":
                        j += 2
                        continue
                    break
                j += 1
            i = j + 1
            out.append(" ident ")
        else:
            out.append(c)
            i += 1
    return "".join(out)


def check_readonly(sql: str, allow_procedures: tuple[str, ...] | list[str] = ()) -> GuardResult:
    if not sql or not sql.strip():
        return GuardResult(False, "Prazna poizvedba.")
    text = _strip(sql)
    # razdeli na stavke po ';' in po vrsticah z GO
    parts: list[str] = []
    for chunk in re.split(r"(?im)^\s*go(?:\s+\d+)?\s*$", text):
        parts.extend(p for p in chunk.split(";"))
    allow = {p.lower() for p in allow_procedures}
    for part in parts:
        toks = re.findall(r"[A-Za-z_@#][A-Za-z0-9_@#$]*|\S", part)
        if not toks:
            continue
        words = [t.lower() for t in toks]
        first = words[0]
        if first not in FIRST_WORDS and not first.startswith("@") and not first.startswith("#") and first not in ("(",):
            if first == ")":
                continue
            return GuardResult(False, f"Stavek se začne z '{toks[0]}', ki v načinu readonly ni dovoljen.")
        for w in words:
            if w in FORBIDDEN:
                return GuardResult(False, f"Ključna beseda '{w.upper()}' ni dovoljena v načinu readonly.")
        # EXEC: samo dovoljene procedure, brez dinamičnega SQL in EXECUTE AS
        for idx, w in enumerate(words):
            if w in ("exec", "execute"):
                nxt = words[idx + 1] if idx + 1 < len(words) else ""
                if nxt in ("as", "(", ""):
                    return GuardResult(False, "EXEC z dinamičnim SQL ali EXECUTE AS ni dovoljen v načinu readonly.")
                if nxt.startswith("@"):
                    return GuardResult(False, "EXEC z vrnjeno vrednostjo/spremenljivko ni dovoljen v načinu readonly.")
                # ime procedure (lahko schema.ime): vzemi zadnji identifikator pred prvim neimenskim žetonom
                j = idx + 1
                name = words[j]
                while j + 2 < len(words) and words[j + 1] == "." and re.match(r"\w", words[j + 2]):
                    j += 2
                    name = words[j]
                if name not in allow:
                    return GuardResult(False, f"Procedura '{name}' ni na seznamu readonlyAllowProcedures.")
    return GuardResult(True)


# ---------------------------------------------------------------------------------------------
# Varovalo "destruktivni ukazi": velja v VSEH načinih (tudi `full`), razen ko je izvajanje izklopljeno.
# Najboljši poskus (statično preverjanje besedila), ne varnostna meja; procedur po meri ne moremo analizirati.
# ---------------------------------------------------------------------------------------------
DESTRUCTIVE_WORDS = {
    "drop", "truncate", "alter", "merge", "shutdown", "kill", "reconfigure", "backup", "restore", "dbcc",
    "grant", "revoke", "deny", "writetext", "updatetext", "setuser", "openrowset", "opendatasource", "bulk",
    "sp_configure", "sp_executesql", "sp_rename", "sp_detach_db", "sp_attach_db", "sp_addlogin", "sp_droplogin",
    "sp_addsrvrolemember", "sp_dropsrvrolemember", "sp_addrolemember", "sp_droprolemember", "sp_password",
    "sp_oacreate", "sp_oamethod", "sp_makewebtask", "sp_delete_job", "sp_add_job", "sp_start_job",
}
DML_STOP = {"select", "insert", "update", "delete", "merge", "drop", "truncate", "alter", "create", "exec", "execute",
            "declare", "set", "if", "while", "begin", "end", "print", "use", "go", "return", "throw", "raiserror"}


def _first_where(words: list[str], start: int, own: set[str]) -> tuple[bool, int]:
    """Poišče WHERE na globini 0 od `start`; vrne (najden, indeks). Konča pri začetku naslednjega stavka."""
    depth = 0
    for i in range(start, len(words)):
        w = words[i]
        if w == "(":
            depth += 1
        elif w == ")":
            depth = max(0, depth - 1)
        elif depth == 0:
            if w == "where":
                return True, i
            if w == ";" or (w in DML_STOP and w not in own):
                return False, i
    return False, len(words)


def check_destructive(sql: str) -> GuardResult:
    if not sql or not sql.strip():
        return GuardResult(True)
    text = _strip(sql)
    for chunk in re.split(r"(?im)^\s*go(?:\s+\d+)?\s*$", text):
        words = [t.lower() for t in re.findall(r"[A-Za-z_@#][A-Za-z0-9_@#$]*|\d+|\S", chunk)]
        for i, w in enumerate(words):
            if w in DESTRUCTIVE_WORDS:
                return GuardResult(False, f"Destruktiven ukaz '{w.upper()}' ni dovoljen (safety.blockDestructive).")
            if w.startswith("xp_"):
                return GuardResult(False, f"Razširjena procedura '{w}' ni dovoljena (safety.blockDestructive).")
            if w in ("exec", "execute"):
                nxt = words[i + 1] if i + 1 < len(words) else ""
                if nxt in ("(", "as", "") or nxt.startswith("@"):
                    return GuardResult(False, "Dinamični EXEC / EXECUTE AS ni dovoljen (skrije lahko destruktivne ukaze).")
            if w == "delete" or (w == "update" and (words[i + 1] if i + 1 < len(words) else "") != "statistics"):
                own = {"from", "set"} if w == "update" else {"from"}
                found, idx = _first_where(words, i + 1, own)
                if not found:
                    return GuardResult(False, f"{w.upper()} brez WHERE ni dovoljen (safety.blockDestructive).")
                tail = words[idx + 1: idx + 5]
                if tail[:3] == ["1", "=", "1"] or tail[:1] == ["(" ] and tail[1:4] == ["1", "=", "1"]:
                    return GuardResult(False, f"{w.upper()} z WHERE 1=1 ni dovoljen (safety.blockDestructive).")
    return GuardResult(True)
