const KNOWN_LANGUAGES = [
  "English",
  "Hindi",
  "Telugu",
  "Tamil",
  "Kannada",
  "Malayalam",
  "Marathi",
  "Punjabi",
  "Bengali",
  "Urdu",
  "Gujarati",
] as const;

export function extractLanguages(formatTag: string): string[] {
  if (!formatTag) return [];
  const lower = formatTag.toLowerCase();
  const found: string[] = [];
  for (const lang of KNOWN_LANGUAGES) {
    const pattern = new RegExp(`\\b${lang.toLowerCase()}\\b`, "i");
    if (pattern.test(lower)) {
      found.push(lang);
    }
  }
  return found;
}

export function showSupportsLanguage(formatTag: string, language: string): boolean {
  if (!language || language === "ALL") return true;
  return extractLanguages(formatTag).includes(language);
}
