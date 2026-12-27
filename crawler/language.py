"""Is this text English? Free, from its script and its commonest words (user, 2026-12-27: the crawler takes only English,
"across everything not just manuals"). It says no only when another language is clear and no page is English: a spec
sheet of numbers, a drawing or a manual with an English half is kept."""
import re
from urllib.parse import urlsplit

_WORDS = {
    "en": "the and of to is be for with are this that from or must before when not if on by an as at it do you your will "
          "should can use have has may all only",
    "es": "el los las del que y para con por una debe antes se lea un es no al como si su esta este o sin más cuando",
    "fr": "le les des du et pour avec une est pas dans sur doit avant au un la ne ce cette que qui ou sont vous votre par",
    "de": "der die das und ist nicht mit für den von zu im auf dem ein eine werden wird oder bei sie nur zur sind durch",
    "it": "il di che per con non una del della dei le gli è sono da nel alla si un al delle essere deve o prima come",
    "pt": "o os as do da dos das que para com por uma não em um é ao ou se no na deve antes seu são como mais",
    "nl": "de het een en van is niet met voor op te zijn worden wordt door of dat bij aan in deze als naar moet uit",
    "sv": "och att det som en är på för med av inte ett till den kan ska från eller vid när om har skall du",
    "da": "og at det som en er på for med af ikke et til den kan skal fra eller ved når om har de du der",
    "no": "og at det som en er på for med av ikke et til den kan skal fra eller ved når om har de du må",
    "fi": "ja on ei että tai kun se ole ovat voi käytä jos sekä mukaan ennen kuin niin myös tämä laitteen saa",
    "pl": "i w na z do nie się jest to że lub oraz przez dla po od przed należy może są jak za przy tym",
    "cs": "a v na se je že do pro s z nebo při není být od jsou může před podle musí za by jako po",
    "sk": "a v na sa je že do pre s z alebo pri nie byť od sú môže pred podľa musí za by ako po",
    "tr": "ve bir bu için ile de da olarak veya değil olan cihaz kadar sonra önce gibi daha her çok en",
    "hu": "a az és hogy nem egy is van meg kell vagy ha csak el ki de mint után előtt lehet készülék",
    "ro": "și de la în cu pe nu este pentru din sau care se un o să sunt prin fi mai trebuie",
    "hr": "i u na je za se da ne s od su ili uređaj prije može kako nije kod sa biti treba",
    "sl": "in v na je za se da ne z od so ali naprava pred lahko kot ni pri biti treba ki",
    "lt": "ir į su yra kad arba ne iš prieš gali būti nuo jei per tik kaip reikia ar po už",
    "lv": "un ir ar no uz lai vai nav pirms var jābūt ja pēc par kas tikai kā tiek ierīces pie",
    "et": "ja on ei et või kui see ning seadme enne tuleb võib kasutage ole peab ka saab oma",
    "vi": "và của là các không cho được trong với để khi này có một người máy từ hoặc bạn sử",
    "id": "dan yang untuk dengan di dari pada tidak atau ini jika dalam akan adalah dapat unit anda jangan ke oleh",
}
# words no other language here uses: five of them on a page mean an English part (IKEA prints 20 languages in a leaflet)
_ONLY_ENGLISH = frozenset("the and with are this that from must before when your will should have only which not".split())
ENGLISH_PART = 5
# one letter is a drawing's or a table's label (V, A, s), not a word
_WORDS = {lang: frozenset(w for w in words.split() if len(w) > 1) for lang, words in _WORDS.items()}
_TOKENS = re.compile(r"[^\W\d_]{2,}")
_OTHER_SCRIPT = re.compile("[\u0370-\u03ff\u0400-\u052f\u0590-\u06ff\u0900-\u0dff\u0e00-\u0e7f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
MIN_WORDS = 30  # fewer on a page say nothing (a title, a drawing's labels)
DIFFERENT = 6  # different ones of a language's words, so one repeated unit or label (mm, do, in) is not a language
SHARE = 0.10  # of a page's words that are a language's commonest ones, for that language to be said


def page_language(text):
    """'en', another language's code, 'script' (Cyrillic, Greek, Arabic, Chinese...) or None when it is not clear."""
    text = text.lower()
    letters = sum(1 for c in text if c.isalpha())
    if letters >= 60 and len(_OTHER_SCRIPT.findall(text)) > 0.4 * letters:
        return "script"
    tokens = _TOKENS.findall(text)
    if len(tokens) < MIN_WORDS:
        return None
    counts = {lang: sum(t in words for t in tokens) for lang, words in _WORDS.items()}
    best = max(counts, key=counts.get)
    if counts[best] < SHARE * len(tokens) or len(_WORDS[best].intersection(tokens)) < DIFFERENT:
        return None
    if best != "en" and counts["en"] * 2 > counts[best]:
        return None  # mixed, or not clear
    return best


# A site's section for another language: the first folder (/de/, /fr-ca/), the second after a country's (/ch/de/), or the
# site's first name (es.brand.com). Not codes that mean something else in English addresses (id, ar, uk, no; cs alone is
# Siemens's and Miele's support section, so Czech needs its country: /cs-cz/).
_SECTIONS = frozenset("fr es de it pt nl sv da fi pl tr ru zh ja ko nb hu ro el bg hr sk sl lt lv et th vi he".split())
_SITES = frozenset("fr es de pt nl pl cs tr ru zh ja ko hu".split())
_LOCALE = re.compile(r"([a-z]{2})[-_][a-z]{2,4}")
# an address that may be a file: 189 of 239 documents under /es/ on prod are English, so only its text can tell
_MAYBE_FILE = re.compile(r"\.(pdf|docx?|xlsx?)\b|wpdmdl=|download|document|literature|media|asset|file|pdf", re.I)


def foreign_section(url):
    """The language of the site section a web page is in, when it is not English; None for a file or when not clear."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    if _MAYBE_FILE.search(f"{parts.path}?{parts.query}"):
        return None
    folders = [f for f in parts.path.split("/")[:-1] if f]
    if any(re.fullmatch(r"en|en[-_][a-z]{2,4}|[a-z]{2}[-_]en", f, re.I) for f in folders[:2]):
        return None  # an English section, also after a country's folder (/it/en/, /ro/en-gb/, /bg_en/)
    for folder in folders[:2]:
        if folder != folder.lower() and len(folder) == 2 and folder != folder.upper():
            break  # part of a code (/dA/cc158ce8...)
        folder = folder.lower()
        locale = _LOCALE.fullmatch(folder)
        code = locale.group(1) if locale else folder
        if code in _SECTIONS or (locale and code == "cs"):
            return code
        if len(folder) != 2:  # only a country's folder may come before the language's
            break
    site = host.split(".")[0]
    return site if host.count(".") >= 2 and site in _SITES else None


_FILE_NAME = re.compile(r"(?:/|%2[Ff])([a-z]{2})\.pdf$")
_FILE_NAMES = (_SITES - {"cs"}) | {"it"}  # small letters only: DR.pdf, rt.pdf and al.pdf are products on prod


def foreign_file(url):
    """The language a PDF is named for when that is its whole name: /datasheet/49941/de.pdf, also written %2Fde.pdf. Speck
    Pumps had 6,822 of them, 1.2 MB and 11 seconds each (prod 2026-12-27); its Spanish ones are half German with some
    English headings, so the text alone does not tell."""
    named = _FILE_NAME.search(re.split(r"[?#]", url, maxsplit=1)[0])
    return named.group(1) if named and named.group(1) in _FILE_NAMES else None


_MAP_LOCALE = re.compile(r"[-_./]([a-z]{2})[-_]([A-Z]{2}|[a-z]{2})(?=[-_.])")
_MAP_CODE = re.compile(r"\.([a-z]{2})\.\d+\.xml$")


def foreign_sitemap(url):
    """True for a sitemap named for another language: prod-de-DE_1.xml, sitemap.Product.de.5.xml, /et-ee/sitemap.xml. IKEA
    lists 1,669, about 1,010 of them these (prod 2026-12-27), each one a request and 10 seconds."""
    if foreign_section(url):
        return True
    name = url.split("?")[0].rsplit("/", 1)[-1]
    locale, code = _MAP_LOCALE.search("/" + name), _MAP_CODE.search(name)
    if locale:
        language, country = locale.groups()
        return language != "en" and (country.isupper() or language in _SECTIONS)
    return bool(code) and code.group(1) in _SECTIONS


def has_english(texts):
    return any(page_language(t) == "en" for t in texts if t)


def not_english(texts):
    """The language of a document clearly in another one with no English page, else None."""
    if any(len(_ONLY_ENGLISH.intersection(_TOKENS.findall(t.lower()))) >= ENGLISH_PART for t in texts if t):
        return None
    said = [page_language(t) for t in texts if t]
    if "en" in said:
        return None
    other = [s for s in said if s]
    return max(set(other), key=other.count) if other else None
