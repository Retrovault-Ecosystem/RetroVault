"""Release details for import. Filename labels are hints, never checksums or identity."""
from dataclasses import dataclass
from pathlib import Path
import re

from .game_variants import VariantClassifier


UNKNOWN = 'Unknown'
STANDARD = 'Standard'
GOOD_DUMP = 'Verified Good Dump'
CONFLICT = 'Conflicting tags'
_REGIONS = {
    **VariantClassifier.REGION_ALIASES,
    'a': 'Australia', 'c': 'China', 'f': 'France', 'g': 'Germany', 'i': 'Italy',
    'k': 'Korea', 's': 'Spain', 'uk': 'UK', 'england': 'UK', 'united kingdom': 'UK',
    'united states': 'USA', 'u.s.a.': 'USA', 'hk': 'Hong Kong', 'br': 'Brazil',
    'kr': 'Korea', 'tw': 'Taiwan', 'fn': 'Finland', 'gr': 'Greece', 'sw': 'Sweden',
    'h': 'Netherlands', 'nl': 'Netherlands',
}
for name in ('Asia', 'Austria', 'Argentina', 'Belgium', 'Chile', 'Denmark', 'Finland',
             'Greece', 'Hong Kong', 'India', 'Indonesia', 'Ireland', 'Israel', 'Latin America',
             'Mexico', 'Netherlands', 'New Zealand', 'Norway', 'Poland', 'Portugal',
             'Russia', 'Scandinavia', 'South Africa', 'South Korea', 'Sweden', 'Switzerland',
             'Taiwan', 'Thailand', 'Turkey', 'United Arab Emirates', 'Vietnam'):
    _REGIONS[name.casefold()] = name

LANGUAGES = {
    'EN': 'English', 'JA': 'Japanese', 'FR': 'French', 'DE': 'German', 'ES': 'Spanish',
    'IT': 'Italian', 'PT': 'Portuguese', 'RU': 'Russian', 'PL': 'Polish', 'ZH': 'Chinese',
    'KO': 'Korean', 'NL': 'Dutch', 'SV': 'Swedish', 'NO': 'Norwegian', 'DA': 'Danish',
    'FI': 'Finnish', 'CS': 'Czech', 'SK': 'Slovak', 'HU': 'Hungarian', 'TR': 'Turkish',
    'AR': 'Arabic', 'EL': 'Greek', 'HE': 'Hebrew', 'TH': 'Thai', 'VI': 'Vietnamese',
    'ID': 'Indonesian', 'HI': 'Hindi', 'RO': 'Romanian', 'CA': 'Catalan', 'HR': 'Croatian',
    'MS': 'Malay', 'BG': 'Bulgarian', 'LT': 'Lithuanian', 'LV': 'Latvian', 'ET': 'Estonian',
    'SL': 'Slovenian', 'SR': 'Serbian', 'FA': 'Persian', 'IS': 'Icelandic',
    'PT-BR': 'Brazilian Portuguese', 'ZH-HANS': 'Simplified Chinese',
    'ZH-HANT': 'Traditional Chinese', 'UK': 'Ukrainian', 'GD': 'Gaelic',
    'GL': 'Galician', 'EO': 'Esperanto', 'KW': 'Cornish', 'NB': 'Norwegian Bokmål',
    'NN': 'Norwegian Nynorsk', 'EU': 'Basque', 'UZ': 'Uzbek', 'TL': 'Filipino',
}
_LANG = {text.casefold(): code for code, name in LANGUAGES.items() for text in (code, name)}
_LANG.update({token: _LANG[label.casefold()] for token, label in VariantClassifier.LANGUAGE_ALIASES.items()})
_LANG.update(dut='NL', nld='NL', swe='SV', tur='TR', ukr='UK', cze='CS', zho='ZH')
# Allow an explicit suffix such as " - Fan Mod" without treating ordinary
# title words or a subtitle like " - Beta Blast" as release information.
_GROUP = re.compile(
    r'\(([^()]*)\)|\[([^\[\]]*)\]|'
    r'\s+[-–—]\s+((?:proto(?:type)?|demo|sample|alpha|beta|pre[ -]?release)(?: \d+)?|'
    r'fan[ -]?(?:mod|translation)|rom hack|unofficial|unlicensed|homebrew|bootleg|'
    r"rev(?:ision)?[ ._-]*[a-z0-9]+|(?:collector'?s?|limited|special|deluxe) edition)"
    r'(?=\s*(?:$|[\[(]))', re.I)
_EDITION = re.compile(
    r"(?:.*\b(?:edition|ed\.|collection|anniversary|collector'?s?|bundle|bonus disc)"
    r"|special|deluxe|limited|promo(?:tional)?|virtual console|nintendo switch online|"
    r"(?:player'?s choice|greatest hits|platinum|classics|competition|kiosk|rerelease|re-release)\b.*)", re.I)
_DUMPS = {
    '!': GOOD_DUMP, 'verified good dump': GOOD_DUMP, 'good dump': 'Good Dump',
    'b': 'Bad Dump', 'bad dump': 'Bad Dump', 'baddump': 'Bad Dump',
    'o': 'Overdump', 'overdump': 'Overdump', 'over dump': 'Overdump',
    'u': 'Underdump', 'underdump': 'Underdump', 'under dump': 'Underdump',
    'unverified': 'Unverified', 'nodump': 'No Dump', 'no dump': 'No Dump',
    'x': 'Bad Checksum', 'bad checksum': 'Bad Checksum',
}
_PLATFORM_TAGS = {
    'sfc': {'st': 'Sufami Turbo', 'np': 'Nintendo Power', 'bs': 'Satellaview'},
    'gb': {'s': 'Super Game Boy', 'c': 'Game Boy Color'},
    'gbc': {'s': 'Super Game Boy', 'c': 'Game Boy Color'},
    'nes': {'pc10': 'PlayChoice-10', 'vs': 'VS. System'},
}
_PLATFORM_TAGS['smc'] = _PLATFORM_TAGS['sfc']


@dataclass(frozen=True, slots=True)
class RomTags:
    title: str
    regions: tuple[str, ...]
    languages: tuple[str, ...]
    quality: str
    kinds: tuple[str, ...]
    details: tuple[str, ...]

    @property
    def needs_review(self):
        return (len(self.regions) > 1 or 'World' in self.regions
                or bool(self.languages) or self.quality != UNKNOWN
                or self.kinds != (STANDARD,))


def _territories(token):
    if token in ('ju', 'uj', 'ue', 'je', 'ej', 'jue', 'uje', 'uej', 'jpu'):
        return [_REGIONS[c] for c in token.replace('jp', 'j')]
    return [_REGIONS[token]] if token in _REGIONS else []


def _language(value):
    code = _LANG.get(value)
    if code:
        return code
    # No-Intro also distinguishes local language variants such as En-US.
    if re.fullmatch('[a-z]{2}-[a-z]{2}', value) and value[:2] in _LANG:
        return value.upper()
    return None


def _translation_language(value):
    # GoodTools examples include [T+Eng1.2_Group] and [T-Fre].
    word = re.split(r'[^a-z]', value.casefold().strip(), maxsplit=1)[0]
    return _LANG.get(word)


def describe_rom(filename):
    """Read all independent labels from the exact file or member being offered."""
    file = Path(filename)
    stem = file.stem
    format_name = file.suffix[1:].lower()
    regions, languages, qualities, kinds, details = [], [], [], [], []

    def add(kind, detail):
        kinds.append(kind)
        details.append(detail)

    def parse(group):
        square = group[2] is not None
        raw = (group[2] if square else group[1] or group[3] or '').strip()
        tag = ' '.join(raw.casefold().split())
        if not tag:
            return group[0]
        # A region in parentheses and a dump flag in brackets can share a letter.
        flag = re.fullmatch(r'([boux])\d*', tag) if square else None
        if flag or (tag in _DUMPS and (len(tag) > 1 or tag == '!')):
            qualities.append(_DUMPS[flag[1] if flag else tag])
            return ''
        special = _PLATFORM_TAGS.get(format_name, {}).get(tag)
        if special and (format_name in ('gb', 'gbc')) == square:
            add('Special editions', special)
            return ''
        trans = re.fullmatch(r'(?:t[+-]|tr +)(.*)', tag) if square else None
        if trans or re.search(r'\b(?:translation|translated|fan[- ]?translation|fan[- ]?translated)\b', tag):
            value = trans[1] if trans else re.sub(r'\b(?:fan|translation|translated|to|in)\b', ' ', tag)
            language = _translation_language(value.strip(' :-_'))
            if language:
                languages.append(language)
            add('Translations', 'Translation' + (f' · {language}' if language else ''))
            return ''
        if square:
            code = re.fullmatch(r'(cr|tr|[ahfpmt])(\d*)(?:[ +_-].*)?', tag)
            if code:
                kind, label = {
                    'a': ('Alternates', 'Alternate'), 'h': ('Fan mods', 'Hack'),
                    'm': ('Fan mods', 'Modified'), 'f': ('Fan mods', 'Fix'),
                    't': ('Fan mods', 'Trainer'), 'p': ('Unofficial', 'Pirate'),
                    'cr': ('Unofficial', 'Crack'), 'tr': ('Translations', 'Translation'),
                }[code[1]]
                add(kind, f'{label} {code[2]}'.rstrip())
                return ''
            if re.fullmatch(r'h(?:ffe|[A-Z0-9]+)', raw, re.ASCII) or tag == 'hffe':
                add('Fan mods', 'Hack · ' + raw)
                return ''
        tokens = [t.strip() for t in re.split(r'[,/+&]', tag)]
        # Short region abbreviations can overlap a language. For example,
        # (EU) is Europe while (En,Eu) is English and Basque.
        if all(_language(t) for t in tokens) and not (tag in {'eu', 'uk', 'nl'} and raw.isupper()):
            languages.extend(_language(t) for t in tokens)
            return ''
        if all(_territories(t) or _language(t) for t in tokens):
            for token in tokens:
                if _territories(token):
                    regions.extend(_territories(token))
                else:
                    languages.append(_language(token))
            return ''
        count = re.fullmatch(r'm(?:ulti[- ]?)?(\d{1,2})', tag)
        if count:
            languages.append(f'{count[1]} languages')
            return ''
        revision = re.fullmatch(r'rev(?:ision)?[ ._-]*([a-z]|\d+[a-z0-9.-]*)', tag)
        if revision:
            add('Revisions', 'Rev ' + revision[1].upper())
        elif re.fullmatch(r'(prg|chr)[ -]?\d+', tag):
            add('Revisions', raw.upper())
        elif re.fullmatch(r'v(?:er(?:sion)?\.?)? *\d+(?:[.]\d+)*[a-z]?', tag):
            add('Revisions', raw)
        elif re.match(r'(?:proto(?:type)?|beta|alpha|demo|sample|preview|pre[ -]?release|unreleased|trial|test version)(?:\b|\d)', tag):
            add('Pre-releases', re.sub(r'^proto\b', 'Prototype', raw, flags=re.I))
        elif re.search(r'\b(?:hack|hacked|mod|modification|fan[- ]?mod|trainer|patch|patched|randomizer|romhack)\b', tag):
            add('Fan mods', raw)
        elif re.match(r"(?:unl|unlicensed|unofficial|pirate[d]?|bootleg|aftermarket|homebrew|fan[- ]?made|pd|public domain)\b", tag):
            add('Unofficial', {'unl': 'Unlicensed', 'pd': 'Public domain'}.get(tag, raw))
        elif _EDITION.fullmatch(tag):
            add('Special editions', raw)
        elif re.fullmatch(r'(?:alt|alternate|alternative)(?: \d+)?', tag):
            add('Alternates', raw)
        elif tag in ('original', 'retail', 'standard'):
            details.append(raw)
        else:
            # Preserve unfamiliar subtitles and flags verbatim. They are not
            # sufficient evidence to call an edition an original.
            add('Other tags', raw)
            return group[0]
        return ''

    title = ' '.join(_GROUP.sub(parse, stem).split()) or stem
    # Do not classify ordinary words inside a title (e.g. "Beta Blast").
    suffix = re.search(r"\b((?:special|limited|deluxe|collector'?s?|anniversary|gold|ultimate) edition)$",
                       title, flags=re.I)
    if suffix:
        add('Special editions', suffix[1])

    def unique(items):
        return tuple(dict.fromkeys(items))

    grades = unique(qualities)
    return RomTags(title, unique(regions), unique(languages),
                   CONFLICT if len(grades) > 1 else next(iter(grades), UNKNOWN),
                   unique(kinds) or (STANDARD,), unique(details) or (STANDARD,))
