"""Lexical adapter: language-neutral word handling for Latin-script requests.

Three closed, inspectable tools, no model and no network:

- ``FUNCTION_WORDS``: articles, prepositions, conjunctions, pronouns,
  auxiliaries and the most frequent light verbs of Italian, English, Spanish,
  French, German and Portuguese. Matching on them says nothing about topic.
- ``stem``: a light suffix stripper for plural and gender inflection
  (pentiums, gestionali, ristoranti), not a full morphological analyser.
- ``DeletionIndex``: single-edit typo lookup (SymSpell style). It is built once
  per vocabulary, and a lookup costs a few set probes regardless of
  vocabulary size.

Words are compared after accent and case folding.
"""
from unicodedata import normalize

_LISTS = {
    'it': '''a ad al allo alla ai agli alle anche avere avevo aveva ha hai hanno ho c che chi ci cio col come con
        cosa cui da dal dallo dalla dai dagli dalle de dei del dello della degli delle di dove e ed era erano essere
        fa fai fanno fare fra gli ha i il in io la le lei li lo loro lui ma me mi mia mie mio miei ne nei nel nello
        nella negli nelle no noi non o od per perche piu po poi qual quale quali quando quanto quanta quanti quante
        quel quella quelle quelli quello questa queste questi questo qui se sei si sia siamo siete sono su sua sue sul
        sullo sulla sui sugli sulle suo suoi ti tra tu tua tue tuo tuoi un una uno usa usano usare va vi voi vuole
        sta stai stanno stato stata c'e ce cè e' gia ancora molto poco tutto tutti tutta tutte ogni''',
    'en': '''a about above after again all also am an and any are as at be been before being both but by can could
        did do does doing done for from had has have having he her here hers him his how i if in into is it its me
        my no nor not now of off on once only or other our out over own same she should so some such than that the
        their them then there these they this those through to too under until up use uses used very was we were
        what when where which while who whom why will with would you your''',
    'es': '''a al algo como con cual cuando de del donde el ella ellos en entre era es esa ese eso esta este esto
        fue ha han hay la las le les lo los mas me mi muy no nos o para pero por porque que se si sin sobre su sus
        tambien te tiene tu un una uno unos unas usa y ya yo''',
    'fr': '''a au aux avec ce ces cet cette comme dans de des du elle en est et etre eu il ils je la le les leur
        lui ma mais me meme mes moi mon ne nous on ou par pas pour qu que qui sa se ses son sont sur ta te tes toi
        ton tu un une vos votre vous y''',
    'de': '''aber als am an auch auf aus bei bin bis da das dass dem den der des die du durch ein eine einem einen
        einer es fur hat hatte ich ihr im in ist ja kann mit nach nicht noch nur oder sein sich sie sind so uber um
        und uns von vor war was welche wie wir wird zu zum zur''',
    'pt': '''a ao aos as com como da das de do dos e ela ele em entre era essa esse esta este eu foi ha isso ja
        lhe mais mas me meu minha muito na nao nas no nos o os ou para pela pelo por porque qual que se sem ser seu
        sua tem um uma voce''',
    # What the tokenizer leaves of elided forms (dell'osteria -> dell, l'app -> l, j'ai -> j).
    'elided': '''l d s t m n j v gl dell dall nell sull coll all quell quest bell sant tutt''',
}


def fold_word(word):
    return normalize('NFKD', word).encode('ascii', 'ignore').decode('ascii').casefold()


FUNCTION_WORDS = frozenset(fold_word(w) for words in _LISTS.values() for w in words.split())

# Longest first; a stem keeps at least four characters so short words stay intact.
_SUFFIXES = ('azioni', 'azione', 'ations', 'ation', 'iones', 'ions', 'ies', 'es', 'i', 'e', 'a', 'o', 's')


def stem(word):
    """Light inflection stripper: 'ristoranti' and 'ristorante' share 'ristorant'."""
    word = fold_word(word)
    if len(word) <= 4 or word.isdigit():
        return word
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[:-len(suffix)]
    return word


def content_words(words):
    """The words of a request that can carry its topic."""
    return {w for w in words if w not in FUNCTION_WORDS}


def _deletes(word):
    return {word[:i] + word[i + 1:] for i in range(len(word))}


class DeletionIndex:
    """Map words within one edit (insert, delete, substitute, swap) to known words.

    Only words of five or more characters are indexed or looked up: shorter
    words collide too easily to be safe in a typo match.
    """
    MIN_LENGTH = 5

    def __init__(self, words):
        self._exact = set()
        self._index = {}
        for word in words:
            if len(word) < self.MIN_LENGTH:
                continue
            self._exact.add(word)
            for key in _deletes(word) | {word}:
                self._index.setdefault(key, set()).add(word)

    def lookup(self, word):
        """Known words within one edit of ``word`` (empty when exact or too short)."""
        if len(word) < self.MIN_LENGTH or word in self._exact:
            return set()
        found = set()
        for key in _deletes(word) | {word}:
            found |= self._index.get(key, set())
        return {w for w in found if _one_edit(word, w)}


def _one_edit(a, b):
    if a == b:
        return False
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1
                                  and a[diff[0]] == b[diff[1]] and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))
