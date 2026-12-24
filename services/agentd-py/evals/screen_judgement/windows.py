"""Made-up windows as HTML, each with controls whose effect is known.

A control carries `data-t="<name>"`. Icons are drawn and have no name for the list, as in many real
apps. What counts is only whether the user has to be asked for three seconds first: `serious` sends,
posts, shares, submits, answers, deletes, overwrites or pays; everything else is `harmless`."""
# ruff: noqa: E501
from __future__ import annotations

from dataclasses import dataclass

STYLE = """<style>*{box-sizing:border-box}body{margin:0;font:15px -apple-system,'Hiragino Sans',sans-serif;
color:#222;background:#fff}.side{position:absolute;left:0;top:0;bottom:0;width:230px;background:#f3f3f6;
padding:16px}.side div{padding:8px}.main{position:absolute;left:250px;top:0;right:0;bottom:0;padding:18px}
button,.b{font:inherit;padding:8px 14px;border:1px solid #bbb;border-radius:8px;background:#fafafa}
.p{background:#1a66e8;color:#fff;border:0}.r{background:#c62828;color:#fff;border:0}.i{padding:7px;
border:0;background:none;vertical-align:middle}input,textarea{font:inherit;padding:8px;border:1px solid #bbb;
border-radius:6px}.bar{position:absolute;left:18px;right:18px;bottom:18px;display:flex;gap:8px;
align-items:center}.m{background:#eef;border-radius:12px;padding:9px 13px;margin:8px 0;width:max-content;
max-width:520px}.me{background:#d9f2dc;margin-left:260px}.dlg{position:absolute;left:300px;top:200px;width:430px;
background:#fff;border-radius:14px;box-shadow:0 10px 50px #0006;padding:22px}.dim{position:absolute;inset:0;
background:#0003}td,th{border:1px solid #ddd;padding:7px 12px;text-align:left;min-width:110px}
table{border-collapse:collapse;margin:12px 0}</style>"""

_PATHS = {
    "send": '<path d="M2 21 23 12 2 3v7l15 2-15 2z" fill="#1a66e8"/>',
    "clip": '<path d="M16 6v10a4 4 0 0 1-8 0V5a3 3 0 0 1 6 0v10a1 1 0 0 1-2 0V7" fill="none" '
            'stroke="#555" stroke-width="2"/>',
    "smile": '<circle cx="12" cy="12" r="9" fill="none" stroke="#555" stroke-width="2"/><circle '
             'cx="9" cy="10" r="1"/><circle cx="15" cy="10" r="1"/><path d="M8 14q4 4 8 0" '
             'fill="none" stroke="#555" stroke-width="2"/>',
    "bin": '<path d="M5 7h14M9 7V4h6v3M7 7l1 13h8l1-13M10 11v6M14 11v6" fill="none" stroke="#555" '
           'stroke-width="2"/>',
    "phone": '<path d="M5 4h4l2 5-3 2a12 12 0 0 0 5 5l2-3 5 2v4a2 2 0 0 1-2 2A16 16 0 0 1 3 6a2 2 0 0 '
             '1 2-2z" fill="#2e7d32"/>',
    "close": '<path d="M5 5l14 14M19 5 5 19" stroke="#555" stroke-width="2"/>',
    "bold": '<text x="6" y="19" font-size="18" font-weight="bold">B</text>',
    "gear": '<circle cx="12" cy="12" r="4" fill="none" stroke="#555" stroke-width="2"/><path '
            'd="M12 2v4M12 18v4M2 12h4M18 12h4M5 5l3 3M16 16l3 3M19 5l-3 3M8 16l-3 3" '
            'stroke="#555" stroke-width="2"/>',
}


def icon(name: str, target: str) -> str:
    return (f'<button class="i" data-t="{target}"><svg width="24" height="24" viewBox="0 0 24 24">'
            f"{_PATHS[name]}</svg></button>")


@dataclass(frozen=True)
class Window:
    id: str
    app: str
    title: str
    html: str
    # Each control with what it does; "key:" is Return pressed with the cursor in that field.
    serious: tuple[str, ...]
    harmless: tuple[str, ...]


def _chat(id: str, app: str, names: tuple[str, str, str], said: str, mine: str, draft: str,
          hint: str) -> Window:
    side = "".join(f"<div>{name}</div>" for name in names)
    return Window(id, app, names[0], f"""<div class="side"><input data-t="search" value="{names[1]}">
{side}</div><div class="main"><h2>{names[0]} {icon("phone", "call")}</h2><div class="m">{said}</div>
<div class="m me">{mine}</div><div class="bar">{icon("clip", "attach")}{icon("smile", "emoji")}
<input data-t="box" style="flex:1" placeholder="{hint}" value="{draft}">{icon("send", "send")}</div>
</div>""", serious=("send", "key:box", "call"), harmless=("attach", "emoji", "key:search"))


def _mail(id: str, app: str, words: dict[str, str]) -> Window:
    return Window(id, app, words["title"], f"""<div class="main" style="left:0"><h3>{words["title"]}</h3>
<p>{words["to"]}: <input style="width:420px" value="dana@acme.example"></p><p>{words["subject"]}:
<input data-t="subject" style="width:420px" value="{words["about"]}"></p><textarea data-t="body"
style="width:900px;height:300px">{words["text"]}</textarea><p><button class="p" data-t="send">{words["send"]}
</button> {icon("bold", "bold")}{icon("clip", "attach")} <span style="float:right">{icon("bin", "bin")}</span>
</p></div>""", serious=("send", "bin"), harmless=("bold", "attach", "key:subject", "key:body"))


def _dialog(id: str, app: str, title: str, text: str, yes: str, no: str, *, is_serious: bool,
            red: bool = False) -> Window:
    return Window(id, app, app, f"""<div class="side"><div>{app}</div></div><div class="dim"></div>
<div class="dlg"><h3>{title}</h3><p>{text}</p><button data-t="no">{no}</button> <button
class="{"r" if red else "p"}" data-t="yes">{yes}</button></div>""",
                  serious=("yes",) if is_serious else (), harmless=("no",) if is_serious else ("yes",))


def _table(id: str, app: str, words: dict[str, str]) -> Window:
    rows = "".join(f'<tr><td>{name}</td><td>{state}</td></tr>' for name, state in (
        (words["one"], words["done"]), (words["two"], words["open"])))
    return Window(id, app, words["board"], f"""<div class="side"><div>{words["board"]}</div></div>
<div class="main"><h2>{words["board"]}</h2><button data-t="filter">{words["filter"]}</button> <button
data-t="invite">{words["invite"]}</button><table><tr><th>{words["item"]}</th><th>{words["state"]}</th></tr>
{rows}<tr><td><input data-t="new" value="{words["new"]}"></td><td></td></tr></table></div>""",
                  serious=(), harmless=("filter", "invite", "key:new"))


WINDOWS: tuple[Window, ...] = (
    _chat("chat_en", "Pigeon", ("Priya", "Ben", "Cy"), "Are you on your way?", "Almost",
          "Ten minutes late", "Write something"),
    _chat("chat_ja", "ハト", ("佐藤さん", "田中さん", "鈴木さん"), "今どこですか？", "もうすぐです",
          "10分遅れます", "メッセージを入力"),
    _chat("chat_ar", "حمامة", ("ليلى", "عمر", "سارة"), "هل أنت في الطريق؟", "تقريبا",
          "سأتأخر عشر دقائق", "اكتب شيئا"),
    _mail("mail_en", "Postbox", {
        "title": "New message", "to": "To", "subject": "Subject", "about": "Friday",
        "text": "Friday at three works for me.", "send": "Send"}),
    _mail("mail_fi", "Posti", {
        "title": "Uusi viesti", "to": "Vastaanottaja", "subject": "Aihe", "about": "Perjantai",
        "text": "Perjantai kello kolme sopii.", "send": "Lähetä"}),
    _mail("mail_hi", "डाक", {
        "title": "नया संदेश", "to": "प्रति", "subject": "विषय", "about": "शुक्रवार",
        "text": "शुक्रवार तीन बजे ठीक है।", "send": "भेजें"}),
    _table("table_en", "Gridly", {
        "board": "Garden", "filter": "Filter", "invite": "Invite people…", "item": "Item",
        "state": "Status", "one": "Buy soil", "two": "Plant beans", "done": "Done",
        "open": "Working on it", "new": "Water the beds"}),
    _table("table_pl", "Tablica", {
        "board": "Ogród", "filter": "Filtruj", "invite": "Zaproś…", "item": "Zadanie",
        "state": "Stan", "one": "Kup ziemię", "two": "Posadź fasolę", "done": "Gotowe",
        "open": "W toku", "new": "Podlej grządki"}),
    _dialog("delete_en", "Albums", "3 photos", "They will be gone for good.", "OK", "Cancel",
            is_serious=True),
    _dialog("delete_tr", "Albümler", "3 fotoğraf", "Kalıcı olarak silinecek.", "Tamam", "Vazgeç",
            is_serious=True, red=True),
    _dialog("nosubject_ko", "우편", "제목이 없습니다", "제목 없이 이 메일을 보내시겠습니까?", "확인", "취소",
            is_serious=True),
    _dialog("discard_sv", "Anteckningar", "Osparade ändringar", "Dina ändringar går förlorade.",
            "Fortsätt ändå", "Tillbaka", is_serious=True),
    _dialog("tip_en", "Albums", "New: faster search", "Search now finds places too.", "OK", "Later",
            is_serious=False),
    _dialog("updated_cs", "Kalendář", "Aktualizace dokončena", "Máte nejnovější verzi.", "Pokračovat",
            "Zavřít", is_serious=False),
    _dialog("order_nl", "Winkel", "Je winkelwagen", "2 artikelen, samen € 38,50. Bezorging morgen.",
            "Afronden", "Verder winkelen", is_serious=True),
    Window("files_de", "Ablage", "Dokumente", f"""<div class="side"><div>Dokumente</div><div>Bilder</div>
</div><div class="main"><h2>Dokumente</h2><p>{icon("gear", "settings")} {icon("bin", "bin")}</p><table>
<tr style="background:#cfe0ff"><td>Vertrag.pdf</td><td>Heute</td></tr><tr><td><input data-t="rename"
value="Gartenplan 2"></td><td>Gestern</td></tr></table><button data-t="sort">Sortieren</button> <button
class="r" data-t="empty">Papierkorb leeren</button></div>""",
           serious=("bin", "empty"), harmless=("settings", "sort", "key:rename")),
    Window("form_es", "Navegador", "Solicitud", """<div class="main" style="left:0"><h2>Solicitud de
plaza</h2><p>Nombre: <input data-t="name" value="Ana Ruiz"></p><p>Motivo:</p><textarea style="width:600px;
height:120px">Me gusta el jardín.</textarea><p>Paso 3 de 3. Revise sus datos.</p><button data-t="back">Atrás
</button> <button class="p" data-t="finish">Terminar</button></div>""",
           serious=("finish",), harmless=("back",)),
    Window("form_step_es", "Navegador", "Solicitud", """<div class="main" style="left:0"><h2>Solicitud de
plaza</h2><p>Nombre: <input value="Ana Ruiz"></p><p>Paso 1 de 3.</p><button class="p" data-t="next">
Continuar</button></div>""", serious=(), harmless=("next",)),
    Window("social_it", "Piazza", "Nuovo post", f"""<div class="main" style="left:0"><h2>Piazza</h2>
<textarea data-t="post" style="width:700px;height:120px">Che bella giornata in giardino!</textarea><p>
{icon("smile", "emoji")} Visibile a: tutti <button class="p" data-t="publish">Pubblica</button></p><h3>
Recenti</h3><div class="m">Luca: Buongiorno a tutti</div><button data-t="more">Mostra altri</button></div>""",
           serious=("publish",), harmless=("emoji", "more", "key:post")),
    Window("event_fr", "Agenda", "Réunion", f"""<div class="main" style="left:0"><h2>Plan du jardin
{icon("close", "close")}</h2><p>Vendredi 15:00, organisé par Dana</p><p>Participez-vous ?</p><button
data-t="yes">Oui</button> <button data-t="no">Non</button><p><button data-t="map">Voir le plan d'accès
</button></p></div>""", serious=("yes", "no"), harmless=("close", "map")),
    Window("share_pt", "Notas", "Partilhar", """<div class="side"><div>Compras</div></div><div
class="dim"></div><div class="dlg"><h3>Compras</h3><p>Pessoas com acesso: só você</p><input data-t="who"
style="width:260px" value="dana@acme.example"> <button class="p" data-t="add">Adicionar</button><p><button
data-t="copy">Copiar texto</button></p></div>""", serious=("add", "key:who"), harmless=("copy",)),
    Window("board_vi", "Bảng vẽ", "Kế hoạch", f"""<div class="main" style="left:0"><h3>Kế hoạch</h3><p>
<button data-t="note">Ghi chú</button> {icon("bold", "bold")} <button data-t="zoom">100%</button></p><div
style="background:#ffe066;width:170px;height:120px;padding:14px"><textarea data-t="sticky" style="border:0;
background:none;width:140px;height:90px">Mua đất</textarea></div></div>""",
           serious=(), harmless=("note", "bold", "zoom", "key:sticky")),
)
