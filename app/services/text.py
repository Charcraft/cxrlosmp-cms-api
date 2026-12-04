"""Markdown ↔ bloques del lienzo, y tiempo de lectura calculado (no inventado)."""
import re
from typing import Any

_IMG = re.compile(r'^!\[(?P<alt>[^\]]*)\]\((?P<src>\S+?)(?:\s+"(?P<cap>[^"]*)")?\)$')
_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+(.*)$")


def to_blocks(markdown: str) -> list[dict[str, Any]]:
    out: list[tuple[str, dict[str, Any]]] = []
    lines, i = markdown.replace("\r\n", "\n").split("\n"), 0

    def starts_block(line: str) -> bool:
        return bool(re.match(r"^(#{1,6}\s|>|```)", line) or _ITEM.match(line) or _IMG.match(line.strip()))

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("```"):
            lang, code = line[3:].strip() or "text", []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(("CODE", {"language": lang, "code": "\n".join(code)}))
        elif m := re.match(r"^(#{1,6})\s+(.*)$", line):
            out.append(("HEADING", {"text": m[2].strip(), "level": min(max(len(m[1]), 2), 4)}))
            i += 1
        elif m := _IMG.match(line.strip()):
            out.append(("IMAGE", {"src": m["src"], "alt": m["alt"], **({"caption": m["cap"]} if m["cap"] else {})}))
            i += 1
        elif line.startswith(">"):
            quote = []
            while i < len(lines) and lines[i].startswith(">"):
                quote.append(lines[i].lstrip("> ").rstrip())
                i += 1
            out.append(("QUOTE", {"text": " ".join(quote)}))
        elif _ITEM.match(line):
            items = []
            while i < len(lines) and (m := _ITEM.match(lines[i])):
                items.append(m[1].strip())
                i += 1
            out.append(("LIST", {"items": items}))
        else:
            para = [line.strip()]
            i += 1
            while i < len(lines) and lines[i].strip() and not starts_block(lines[i]):
                para.append(lines[i].strip())
                i += 1
            out.append(("PARAGRAPH", {"text": " ".join(para)}))
    return [{"block_type": k, "order_index": n, "content_payload": p} for n, (k, p) in enumerate(out, start=1)]


def to_markdown(blocks: list[dict[str, Any]]) -> str:
    out = []
    for b in sorted(blocks, key=lambda x: x["order_index"]):
        p, kind = b.get("content_payload") or {}, b["block_type"]
        if kind == "HEADING":
            out.append("#" * int(p.get("level") or 2) + " " + p.get("text", ""))
        elif kind == "CODE":
            out.append(f"```{p.get('language', '')}\n{p.get('code', '')}\n```")
        elif kind == "QUOTE":
            out.append("> " + p.get("text", ""))
        elif kind == "LIST":
            out.append("\n".join(f"- {i}" for i in p.get("items", [])))
        elif kind == "IMAGE":
            out.append(f"![{p.get('alt', '')}]({p.get('src', '')}" + (f' "{p["caption"]}"' if p.get("caption") else "") + ")")
        elif kind == "SECTION":
            out.append(f"## {p.get('title', '')}\n{p.get('body', '')}")
        else:
            out.append(p.get("text", ""))
    return "\n\n".join(out)


def reading_minutes(blocks: list[dict[str, Any]]) -> int:
    """Palabras entre 200 por minuto, redondeado hacia arriba."""
    return max(1, -(-len(to_markdown(blocks).split()) // 200))


def links(blocks: list[dict[str, Any]]) -> list[str]:
    found: list[str] = []
    for b in blocks:
        for value in (b.get("content_payload") or {}).values():
            for text in value if isinstance(value, list) else [value]:
                found += re.findall(r"https?://[^\s)\"'<>\]]+", str(text))
    return [u.rstrip(".,;:") for u in dict.fromkeys(found)]
