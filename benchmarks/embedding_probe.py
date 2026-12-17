"""Explicit local-only BGE-M3 experiments. No model installation or fallback."""
from collections import defaultdict
from math import isfinite, sqrt
from pathlib import Path
import sys
from time import perf_counter

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from aieos_models import ollama

MODEL = 'bge-m3:latest'


class EmbeddingProbe:
    def __init__(self):
        entry = next((item for item in ollama('tags')['models']
                      if (item.get('name') or item.get('model')) == MODEL),None)
        if not entry or entry.get('remote_host') or entry.get('remote_model'):
            raise ValueError(f'{MODEL} absent du catalogue Ollama local. Aucun téléchargement lancé.')
        info = ollama('show',{'model':MODEL})
        if ('embedding' not in (info.get('capabilities') or ())
                or info.get('remote_host') or info.get('remote_model')):
            raise ValueError('Capacité locale d’embedding non confirmée.')
        self.digest = entry.get('digest')
        self.calls = 0
        self.seconds = 0.
        self.input_tokens = []

    def embed(self,texts):
        from aieos import request
        if not texts or len(texts)>32:
            raise ValueError('Lot synthétique limité à 32 textes.')
        start = perf_counter()
        result = request('/api/embed',{'model':MODEL,'input':texts,'truncate':False},timeout=90)
        self.calls += 1
        self.seconds += perf_counter()-start
        self.input_tokens.append(result.get('prompt_eval_count'))
        vectors = result.get('embeddings') or []
        if len(vectors)!=len(texts) or any(len(vector)!=1024 for vector in vectors):
            raise ValueError('Dimensions BGE-M3 inattendues.')
        return [unit(vector) for vector in vectors]

    def metrics(self):
        measured = sum(self.input_tokens) if all(type(n) is int for n in self.input_tokens) else None
        return {'model':MODEL,'digest':self.digest,'calls':self.calls,'seconds':self.seconds,
                'input_tokens':measured,'cloud_calls':0}


def unit(vector):
    if not vector or any(type(n) not in (int,float) or not isfinite(n) for n in vector):
        raise ValueError('Vecteur invalide.')
    norm = sqrt(sum(n*n for n in vector))
    if not norm:
        raise ValueError('Vecteur nul.')
    return tuple(n/norm for n in vector)


def nearest(query, candidates, *, floor=0.5):
    ranked = []
    for ident, vector in candidates:
        if len(query)!=len(vector):
            raise ValueError('Dimensions incompatibles.')
        score = sum(a*b for a,b in zip(query,vector))
        if score >= floor:
            ranked.append((-score,ident))
    return [ident for _,ident in sorted(ranked)]


def rrf(*rankings, offset=60):
    merged = defaultdict(float)
    for ranking in rankings:
        for rank, ident in enumerate(dict.fromkeys(ranking),1):
            merged[ident] += 1/(offset+rank)
    return sorted(merged,key=lambda ident:(-merged[ident],ident))
