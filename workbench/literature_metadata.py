"""Paper metadata recorded by the Agent, separate from indexed full-text editions."""
import json

SCHEMA = """CREATE TABLE IF NOT EXISTS research_metadata(
    chat TEXT REFERENCES chats(id), identity TEXT NOT NULL, record TEXT NOT NULL,
    PRIMARY KEY(chat,identity))"""

# Prior versions stored metadata under synthetic .txt paths in the PDF library.
LEGACY_METADATA = "(l.path LIKE 'literature/%.txt' AND substr(p.data,1,5) != x'255044462d')"


def records(db, chat):
    current = [json.loads(row[0]) for row in db.execute(
        "SELECT record FROM research_metadata WHERE chat=? ORDER BY rowid", (chat,))]
    identities = {item["doi"].casefold() for item in current if item.get("doi")}
    legacy = db.execute("SELECT p.title,p.author,l.path,p.pages FROM research_library l "
                        "JOIN research_pdfs p USING(sha) WHERE chat=? AND " + LEGACY_METADATA,
                        (chat,))
    for title,author,path,pages in legacy:
        page = json.loads(pages)[0]
        header,_,abstract = page.partition("\n\n")
        doi = next((line[5:].strip() for line in header.splitlines() if line.startswith("DOI: ")), "")
        if doi and doi.casefold() in identities:
            continue
        if doi:
            identities.add(doi.casefold())
        current.append(dict(title=title,author=author,path=path,doi=doi,abstract=abstract,legacy=True))
    return current
