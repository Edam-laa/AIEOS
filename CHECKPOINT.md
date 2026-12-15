# Checkpoint technique AIEOS

État du 15 décembre 2026, préparé pour la branche `review/conversational-mvp`.

## Parcours opérationnels

- L’interface web permet de choisir un projet, de poursuivre une conversation, de joindre des fichiers et de suivre le journal d’exécution. La base SQLite des conversations conserve les pièces jointes, résultats, autorisations et événements. LangGraph réutilise sa base de checkpoints.
- Le routage automatique utilise Python pour les opérations déterministes prises en charge et Ollama pour les analyses locales. Les missions complexes peuvent produire un plan dont les étapes locales se transmettent leurs résultats. Le prompt original est conservé, et le journal indique la fragmentation, la compression et la réutilisation des analyses.
- Les missions Codex passent par un écran d’autorisation et un contrôle de quota. Une demande bloquée reste en attente. Les identifiants de session observés alimentent le lien d’ouverture dans Codex. Le Coding Executor prépare un diff sur des copies et vérifie le candidat avec des tests indépendants.

## Preuves de validation

| Vérification | Résultat observé |
| --- | --- |
| Tests de non-régression et d’intégration du projet | 151 tests réussis lors de la validation du MVP. Les tests d’intégration utilisent des fournisseurs simulés. |
| Navigateur | Lecture de la première ligne d’un fichier par Python, journal affiché, réponse retrouvée après rechargement et réouverture depuis la barre latérale. Affichage vérifié à 390 px sans débordement horizontal. |
| Ollama | Réponse exacte avec Nemotron 3 Nano 4B en mode Auto. Mission locale menée à terme avec Qwen 3 4B sur une RTX 3050. Le catalogue des deux modèles indiquait une capacité texte sans vision. |
| Documents | Extraction effective du texte d’un PDF de test avec `pdftotext`. |
| Codex App Server | Configuration effective contrôlée et préparation d’une session éphémère en lecture seule. Le tour modèle, la reprise et les liens natifs ont été couverts par simulation. |

La commande complète des tests hors ligne figure dans le [README](README.md#vérifier-hors-ligne).

## Limites et sandbox Windows

- Sur le PC de validation, le backend Windows `unelevated` a refusé le contrôle de lecture restreinte requis par le Coding Executor. Ce mode s’arrête avant l’inférence si le contrôle échoue. Le backend MXC essayé pendant la validation n’a pas pu initialiser son environnement de sécurité. L’analyse en lecture seule peut emprunter le parcours App Server sans environnement d’exécution, avec les sources explicitement autorisées. Ce parcours a été vérifié jusqu’à la préparation de session. [Documentation du sandbox Windows de Codex](https://learn.chatgpt.com/docs/windows/windows-sandbox)
- Les images nécessitent un modèle dont le catalogue confirme la capacité image. Sur les modèles Ollama vérifiés, cette capacité est indisponible. L’extraction PDF exige une couche de texte et un `pdftotext` fonctionnel. Les formats XLS historiques et l’OCR sont hors du MVP.
- L’estimation de quota est une estimation manuelle. Les compteurs réellement reçus apparaissent dans le journal. Les Skills, MCP et sous-agents sont inventoriés, et l’activation de capacités supplémentaires se fait dans Codex natif.

## Reprise de la revue

La branche de revue rassemble les sources, les tests, le fichier de dépendances et l’interface web. Conservez les données d’exploitation sur le PC, notamment les bases SQLite, les exports de sessions, les pièces jointes, les dossiers de missions et de développement, les configurations privées et les sauvegardes. Avant une publication ultérieure, examinez le contenu indexé et contrôlez les secrets dans l’historique destiné au partage.

Utilisez ce checkpoint pour reprendre le contexte dans Codex ou ChatGPT. Pour tout changement soumis en revue, indiquez le SHA de départ, les fichiers touchés et les tests effectivement exécutés. Le blocage du Coding Executor sous `unelevated` reste à vérifier sur un backend Windows qui applique les lectures restreintes.
