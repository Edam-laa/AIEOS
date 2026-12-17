# Checkpoint AIEOS V1.2

**Base expérimentale** `81578528f40e962159210500f5bbdcf9ec8cff9f`, branche `review/conversational-mvp`. Les étapes antérieures sont conservées dans [CHECKPOINT_HISTORY.md](CHECKPOINT_HISTORY.md). La copie de l’historique a la même empreinte Git que le checkpoint de base.

## Décisions de livraison

| Composant | Décision | Résultat et limite |
| --- | --- | --- |
| Routage déterministe | ADOPT | Les quatre cas du reviewer sont orientés vers le projet. La compatibilité hors ligne de l’application reste distincte d’une consigne d’exécution hors ligne. |
| Classification JSON locale | EXPERIMENT | Un appel borné aux relances ambiguës avec contexte de projet. Le résultat peut orienter vers une lecture locale. Il ne peut accorder ni permission d’écriture ni accès cloud. |
| Similarité par trigrammes | REJECT | Témoin lexical inférieur au routeur déterministe. |
| Rappel automatique FTS5 | ADOPT | Notes actives du même projet, provenance et budget adapté. Les réponses enrichies sont exclues de l’historique réinjecté et du transfert automatique vers Codex. Le corpus reste sensible aux reformulations sans terme commun. |
| BGE-M3, cosinus exact et RRF | DEFER | Comparaisons prêtes. `bge-m3:latest`, 1,2 Go, absent du catalogue local. Aucun téléchargement et aucun résultat vectoriel revendiqué. FAISS reste hors périmètre. [Fiche Ollama](https://registry.ollama.com/library/bge-m3) |
| Passerelle MCP stdio | EXPERIMENT | `search_code` et `recall` seulement. Projet et chemin fixés au lancement, exclusions Git, extraits bornés, contrôle des secrets reconnaissables et rappel limité aux identifiants autorisés. Aucun changement de configuration globale ou du Coding Executor MXC. |
| `run_tests` via MCP | DEFER | Le chemin d’autorisation et d’exécution protégée demeure celui d’AIEOS. |
| Interface commune aux moteurs | DEFER | Les services de lecture sont réutilisés. Python, Ollama, Codex, l’interface web, SQLite et LangGraph conservent leurs parcours. |

## Preuves locales

### Routage

Sur **100 demandes synthétiques indépendantes** en français et anglais, séparées des exemples de développement et des quatre demandes du reviewer.

| Routeur | Accuracy | Macro-F1 | Médiane | Projet classé général | Appels supplémentaires |
| --- | ---: | ---: | ---: | ---: | ---: |
| Base | 76 % | 0,824 | 49,65 µs | 23 | 0 |
| Déterministe V1.2 | 92 % | 0,936 | 62,15 µs | 7 | 0 |
| Témoin trigrammes | 57 % | 0,561 | 291,30 µs | 2 | 0 |

Le témoin trigrammes a orienté neuf demandes générales vers le projet et manqué une opération exacte. Le routeur V1.2 a préservé les commandes exactes du corpus et n’a fait aucune erreur sur les huit contrôles de contraintes cloud, contre deux en base. Sur six relances fictives, Nemotron a donné cinq étiquettes JSON correctes. La sortie restante a été rejetée avec repli conversationnel. Le premier appel a pris 10,839 s et les cinq suivants entre 0,389 et 0,497 s.

### Mémoire et MCP

- Sur 14 requêtes, Recall@4 **18,2 % → 63,6 %**, Precision@4 **4,5 % → 18,2 %** et MRR **0,182 → 0,636**, par rapport à l’historique actif. Exactitude extractive **2/14 → 10/14**. Latence médiane **17,04 → 20,83 ms**. Zéro fuite interprojet et zéro résultat obsolète.
- Sur une note fictive entre deux conversations du même projet, Nemotron a cité `[M1]` et retrouvé les 17 jours attendus. **449 tokens d’entrée, 23 de sortie**, 12,372 s de bout en bout.
- Le **SDK MCP 1.30.0**, isolé de la venv principale, a négocié le protocole `2025-11-25`. Le client a appelé les deux outils, avec un symbole retrouvé à la ligne **1201** et une seule note active autorisée. **Codex 0.166.0** a découvert les deux outils dans un profil temporaire. Les appels d’outils ont été vérifiés via le client SDK, la découverte via Codex. Aucun tour de modèle. [SDK MCP](https://pypi.org/project/mcp/1.30.0/) · [Protocole App Server](https://learn.chatgpt.com/docs/app-server)
- Les fichiers du reviewer nommés `aieos_mcp.py` et `mesurer_tokens.py` n’étaient pas présents dans les pièces jointes ni le dépôt. L’adaptateur utilise les services internes existants.

## Contexte, coût et acceptation

AIEOS distingue les estimations du prompt, de l’historique, des sources, des pièces, de la mémoire et du contexte ajouté lors d’une délégation. Les tokens des résultats d’outils Codex et du contexte interne restent inconnus lorsque le fournisseur ne les ventile pas. Le résumé de tests extrait les erreurs importantes indépendamment de la fin tronquée des journaux.

**Référence cloud antérieure à V1.2.** L’unique tour via le Coding Executor sur `pricing.py` sous MXC strict a réussi en **24,827 s**. Deux tests indépendants ont passé, les originaux étaient intacts et l’ouverture de la même session a été confirmée par Codex natif. **54 471 tokens d’entrée**, dont **36 152 en cache**, et **288 tokens de sortie**. Quota principal **39 % → 37 %**, secondaire **13 % → 13 %** avec réserve **10 %**. Les reçus et identifiants restent privés.

Le comparateur à trois bras est prêt et a passé son contrôle sur des résultats fictifs. Il rapporte les tokens cloud effectivement observés par tâche réussie et conserve le coût des échecs au numérateur. La comparaison ultérieure sur un projet réel séparera Codex seul, Codex avec la passerelle et l’interface AIEOS hybride.

**Non-régression finale** : **192 tests réussis en 83,414 s**, dont les 187 existants. Aucun nouveau tour cloud. La recherche vectorielle et le benchmark cloud restent en attente. Les commits sont locaux avant autorisation de publication.
