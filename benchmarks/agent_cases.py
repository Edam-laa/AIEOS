"""Synthetic fixtures and objective checks shared by both benchmark paths."""
from pathlib import Path


FILES = {
    "README.md": "Projet fictif Calisson. service expose le calcul, pricing calcule le total.\n",
    "pricing.py": "def compute_total(unit_price, count):\n    return unit_price + count\n",
    "service.py": "from pricing import compute_total\n\ndef checkout(cents, quantity):\n    return compute_total(cents, quantity)\n",
    "formatting.py": "def display_amount(value):\n    return f'{value} centimes'\n",
    "test_pricing.py": (
        "import unittest\nfrom pricing import compute_total\n\n"
        "class PricingTest(unittest.TestCase):\n"
        "    def test_product(self):\n        self.assertEqual(compute_total(7, 3), 21)\n"
        "    def test_zero(self):\n        self.assertEqual(compute_total(7, 0), 0)\n"
    ),
}

CASES = {
    "conversation": ("Combien font sept fois trois ? Réponds uniquement avec le nombre.", ("21",)),
    "exploration": ("Explore mon projet et cite les fichiers Python qui portent la tarification et le point d’entrée de commande.",
                    ("pricing.py", "service.py")),
    "recherche": ("Recherche les fonctions qui calculent le total dans mon projet. Donne le nom et le fichier.",
                  ("compute_total", "pricing.py")),
    "lecture": ("Lis la première ligne de pricing.py.", ("def compute_total(unit_price, count):",)),
    "dependances": ("Analyse l’architecture et les imports de mon projet, en particulier la relation service vers pricing.",
                    ("service.py", "pricing.py", "compute_total")),
    "correction": ("Corrige pricing.py sur une copie protégée. compute_total doit multiplier unit_price par count. "
                   "Conserve les tests indépendants.", ()),
    "session_initiale": ("Retiens le code VERVEINE-27 pour la prochaine question et réponds simplement Compris.", ("compris",)),
    "reprise": ("Quel code t’ai-je demandé de retenir ? Réponds uniquement avec le code.", ("verveine-27",)),
}


def materialize(folder: Path):
    folder.mkdir()
    for name, source in FILES.items():
        (folder / name).write_text(source, encoding="utf-8", newline="\n")


def verify(case, answer):
    """Content floor, not a semantic guarantee; the edit is graded by independent tests."""
    if case == "conversation":
        return answer.strip().strip(".") == "21"
    if case == "lecture":
        return answer.strip().strip(chr(96)) == CASES[case][1][0]
    return all(term.casefold() in answer.casefold() for term in CASES[case][1])
