# Checkpoint AIEOS V1.2

## Correctif V1.2.1 — Fiabilité de l’inférence locale

**Base** `f39452cd48372e08aa4cf7271f035e64e070ead9`. Le journal de l’incident et une reproduction hors ligne sur cette base confirment le mécanisme. L’inventaire initial était traité par Python. La relance demandant une explication fonctionnelle tombait dans l’analyse intégrale, avec neuf fragments d’orchestrateur et deux de graphe. Avec deux troncatures injectées aux mêmes étapes, la reproduction atteint onze appels d’extraction. Le premier fragment consomme l’unique reprise disponible (448 → 896 tokens), puis le premier fragment du graphe s’arrête à 448 tokens. Aucune synthèse n’est lancée.

L’inventaire reste déterministe. Pour une demande sur le rôle ou la collaboration de modules Python, AIEOS sélectionne les fichiers du périmètre, réutilise la recherche locale pour classer les éléments AST et cite les lignes sources. Les deux fichiers nommés dans la relance suffisent. La vue d’ensemble sélectionne les quatre modules responsables du routage, du graphe, de la mémoire et des tests indépendants du Coding Executor. Ollama ne peut sélectionner que des identifiants de preuves complémentaires. La réponse affichée est assemblée par Python. La sélection structurée s’appuie sur le champ `format` de l’API locale. [Documentation Ollama](https://docs.ollama.com/capabilities/structured-outputs)

Deux reprises au plus par tour, une par appel tronqué avec texte utile. Plafonds cumulés de 40 appels, 96 000 tokens d’entrée estimés et 24 000 tokens de génération réservés. Le classement part de 192 tokens et plafonne à 384 en reprise, l’extraction plafonne à 896. Un échec d’inférence conserve les preuves et peut laisser le tour à examiner. Une sélection invalide est écartée et journalisée lorsque les preuves fonctionnelles couvrent déjà tous les fichiers. Une source demandée absente ou illisible empêche une réponse complète. Les contrôles de chemins rejettent aussi un chemin inventé qui partage le nom d’un fichier réel.

### Rejeu local du 19 décembre 2026

Deux demandes réelles, rejouées dans l’ordre via l’orchestrateur et son graphe sur des conversations SQLite temporaires. Même contexte de 16 384 tokens, thinking désactivé et aucune inférence cloud. Le second cas de chaque modèle bénéficie de la réutilisation de deux extractions de fichiers et d’un modèle déjà chargé. La RAM et la VRAM totales sont les pics relevés sur la machine. Les tokens sont les compteurs Ollama observés, distincts des estimations et de la longueur des paragraphes assemblés par Python.

| Cas | Moteur | Appels | Entrée / sortie | Durée totale | RAM système (Mio) | VRAM totale / modèle (Mio) | Résultat |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| Collaboration, incident initial | Nemotron 3 Nano 4B | 11 | 46 632 / 4 266 | 146,7 s | 17 649 en fin de tour | pic inconnu / 3 021 | À examiner, 2 échecs, 1 reprise |
| Rôle des modules | Nemotron 3 Nano 4B | 1 | 1 088 / 6 | 13,132 s | 17 776 | 4 521 / 3 021 | Terminé, 4 modules |
| Collaboration | Nemotron 3 Nano 4B | 1 | 902 / 6 | 1,766 s | 17 905 | 3 572 / 3 021 | Terminé, 2 modules |
| Rôle des modules | Qwen3.5 4B | 1 | 935 / 9 | 9,972 s | 17 918 | 4 538 / 3 391 | Terminé, 4 modules |
| Collaboration | Qwen3.5 4B | 1 | 781 / 7 | 1,901 s | 17 854 | 4 540 / 3 391 | Terminé, 2 modules |

Les quatre réponses ont satisfait les mêmes contrôles. Sources inchangées, références vérifiées dans les fichiers Python et aucun fragment ni reprise. Pour la collaboration, les citations établissent la construction du graphe, l’injection du traitement local, le passage par `classify` et `other`, le rappel conditionnel du traitement, le retour de `local_result` et les checkpoints SQLite. Pour la vue d’ensemble, elles établissent aussi le rôle de `recommend()`, le filtre par périmètre de l’index FTS et les tests indépendants avant et après la génération du candidat. Les deux modèles ont livré la même couverture factuelle sur ces demandes. L’offload GPU rapporté par Ollama est de 100 % sur les quatre rejeux. Le catalogue réel et le test hors ligne refusent `qwen3-embedding:0.6b` pour la conversation.

**Limites.** Le contrôle AST établit des appels, conditions et passages d’état repérables statiquement. La couverture peut être plus limitée pour les imports dynamiques et les projets mixtes. Les latences correspondent à des rejeux individuels sur cette machine et incluent le chargement du premier modèle de chaque série. Le gain relatif au premier cas ne peut être comparé à l’ancien inventaire Python, qui consommait zéro appel mais ne couvrait pas les rôles demandés. FTS5, MCP et les protections MXC ont été préservés. Aucun RAG hybride ni modèle ajouté.

**Non-régression.** 195 tests hors ligne réussis, dont trois nouveaux contrôles sur l’explication fonctionnelle et les sorties invalides, le plafond des reprises et le rejet du modèle d’embeddings en conversation.

### Résultats V1.2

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
