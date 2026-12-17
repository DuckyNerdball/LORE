// A paragraph split into sentences, for a click on one to pick it. Light on purpose: a full stop followed by space and a
// capital (or an opening quote) ends a sentence, unless it ends a common abbreviation ("Mr.", "St.", "etc.").
const ABBREV = /(?:^|\s)(?:Mr|Mrs|Ms|Dr|Prof|St|Sr|Jr|Mt|Capt|Col|Gen|Lt|Sgt|No|vs|etc|i\.e|e\.g)\.$/i;
const END = /([.!?\u2026]+["\u201d\u2019')\]]*)(\s+)(?=["\u201c\u2018'(]?[A-Z0-9\u00c0-\u00de])/g;

export function splitSentences(text: string): string[] {
  const out: string[] = [];
  let start = 0;
  let acc = "";
  for (const m of text.matchAll(END)) {
    const end = m.index + m[1].length + m[2].length;
    const piece = text.slice(start, end);
    if (ABBREV.test(piece.trimEnd())) continue;
    out.push(acc + piece);
    acc = "";
    start = end;
  }
  const rest = acc + text.slice(start);
  if (rest) out.push(rest);
  return out;
}
