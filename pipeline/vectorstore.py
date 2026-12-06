"""Tiny TF-IDF vector/document store for JDs, rubrics and PoC guides (no external dependencies)."""
import json, math, re
from collections import Counter

STOP = set("a an the and or of to in for on with by is are be as at from that this it its into their our your not".split())


def tokens(text):
    return [t for t in re.findall(r"[a-z0-9#+]+", text.lower()) if t not in STOP and len(t) > 1]


class VectorStore:
    def __init__(self, docs=None):
        self.docs, self.idf = [], {}
        if docs:
            self.build(docs)

    def build(self, docs):
        df = Counter()
        toks = [tokens(x["text"]) for x in docs]
        for t in toks:
            df.update(set(t))
        n = len(docs)
        self.idf = {w: math.log((1 + n) / (1 + c)) + 1 for w, c in df.items()}
        self.docs = [dict(x, vec=self._vec(t)) for x, t in zip(docs, toks)]

    def _vec(self, toks):
        tf = Counter(toks)
        v = {w: c * self.idf.get(w, 0) for w, c in tf.items() if w in self.idf}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        return {w: x / norm for w, x in v.items()}

    def query(self, text, k=3, kind=None, meta=None):
        q = self._vec(tokens(text))
        out = []
        for doc in self.docs:
            if kind and doc.get("kind") != kind:
                continue
            if meta and any(doc.get(a) != b for a, b in meta.items()):
                continue
            s = sum(w * doc["vec"].get(t, 0) for t, w in q.items())
            out.append((round(s, 3), {k2: v for k2, v in doc.items() if k2 != "vec"}))
        return sorted(out, key=lambda x: -x[0])[:k]

    def save(self, path):
        path.write_text(json.dumps({"idf": self.idf, "docs": self.docs}))

    @classmethod
    def load(cls, path):
        s = cls(); j = json.loads(path.read_text()); s.idf, s.docs = j["idf"], j["docs"]
        return s
