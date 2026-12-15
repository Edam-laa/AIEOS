# Checkpoint technique AIEOS

État du 15 décembre 2026, base `72903f127c2300265940c66a3c0450d2288ed726`, branche `review/conversational-mvp`.

## Parcours opérationnels

- L’interface web permet de choisir un projet, de poursuivre une conversation, de joindre des fichiers et de suivre le journal d’exécution. La base SQLite des conversations conserve les pièces jointes, résultats, autorisations et événements. LangGraph réutilise sa base de checkpoints.
- Le routage Auto utilise Python pour les opérations déterministes prises en charge. Il tient compte de la vision, des tests disponibles et de la taille du contexte pour proposer Ollama ou Codex. Une estimation de quota et une autorisation distincte restent nécessaires avant Codex. Sans estimation, une demande complexe reste locale avec une limite signalée.
- La sélection du contexte combine les noms de fichiers explicitement mentionnés et un inventaire déterministe du dépôt. Elle classe les chemins, les déclarations de fonctions et classes, et un extrait du contenu selon les termes de la demande. Elle écarte les dossiers privés, liens et jonctions, et limite la sélection automatique à huit fichiers. Pour une modification, les tests découverts sont séparés des fichiers modifiables.
- Les plans peuvent enchaîner Python, Ollama et Codex. Les résultats déterministes et locaux sont enregistrés dans le plan. Une demande de délégation d’une tâche Codex crée un tour en attente d’autorisation avec le prompt, le fichier et les résultats transmis affichés dans la conversation. Après la réponse Codex, les étapes Python ou Ollama dépendantes reprennent et les résultats sont enregistrés. Aucun appel cloud n’a lieu lors de la planification ou avant l’autorisation du tour.
- Le prompt original, les conversations, les checkpoints LangGraph des tours locaux, les journaux, les reçus et les liens Codex natifs sont conservés. Le journal `Efficacité` et le résultat de chaque tour indiquent le nombre d’appels évités par Python, les utilisations du cache et les compteurs de tokens effectivement reçus. Les estimations de quota restent distinctes de ces compteurs.
- Les missions Codex passent par un écran d’autorisation et un contrôle de quota. Une demande bloquée reste en attente. Les identifiants de session observés alimentent le lien d’ouverture dans Codex. Le Coding Executor prépare un diff sur des copies et vérifie le candidat avec des tests indépendants.

## Preuves de validation

| Vérification | Résultat observé |
| --- | --- |
| Tests de non-régression et d’intégration du projet | 157 tests hors ligne réussis après cette modification, contre 151 au checkpoint précédent. Les nouveaux cas couvrent le contexte implicite et les capacités, la séparation des tests, le transfert Python → Codex → Ollama, l’autorisation cloud, le refus de sources modifiées et les deux chemins de repli du sandbox. Les fournisseurs cloud des tests sont simulés. |
| Navigateur | Lecture de la première ligne d’un fichier par Python, journal affiché, réponse retrouvée après rechargement et réouverture depuis la barre latérale. Affichage vérifié à 390 px sans débordement horizontal. |
| Ollama | Réponse exacte avec Nemotron 3 Nano 4B en mode Auto. Mission locale menée à terme avec Qwen 3 4B sur une RTX 3050. Le catalogue des deux modèles indiquait une capacité texte sans vision. |
| Documents | Extraction effective du texte d’un PDF de test avec `pdftotext`. |
| Codex App Server | Configuration effective contrôlée et préparation d’une session éphémère en lecture seule. Le tour modèle, la reprise et les liens natifs ont été couverts par simulation. |
| Sandbox Windows réel, sans inférence | `unelevated` a échoué à lancer le sandbox natif dans cet environnement (`registered Core process has no package identity`), et `elevated` a signalé un service de provisionnement indisponible. MXC a confirmé la lecture de la copie, le refus de lecture hors périmètre et le refus d’écriture hors copie. Un test Python réel a ensuite réussi dans MXC sous le profil restreint (`1 test`, `OK`). |
| Code web | `node --check web/app.js` et `git diff --check` réussis. Le dialogue d’autorisation montre désormais aussi l’avertissement du Coding Executor. |

La commande complète des tests hors ligne figure dans le [README](README.md#vérifier-hors-ligne).

## Limites et sandbox Windows

- Le Coding Executor essaie le profil de lectures restreintes du backend configuré, puis MXC sous le même profil si `unelevated` échoue. MXC a réussi les contrôles natifs sur ce PC, ce qui rétablit la préparation et les tests indépendants sans élargir les lectures. Si les lectures restreintes échouent aussi, le repli `workspace-write` exige l’autorisation donnée après affichage de son périmètre plus large, puis un contrôle réel de l’écriture dans la copie et du refus hors copie. Ce repli peut lire d’autres fichiers accessibles au compte. Le réseau reste désactivé et un échec bloque l’inférence. Aucun tour Codex de développement réel n’a été lancé pour cette validation. [Documentation du sandbox Windows de Codex](https://learn.chatgpt.com/docs/windows/windows-sandbox)
- La recherche automatique est lexicale et bornée aux 500 premiers fichiers admissibles, à quatre niveaux et à 12 Ko lus par fichier. Elle peut manquer une relation conceptuelle sans mots communs. L’utilisateur peut toujours choisir les fichiers manuellement. Une tâche Codex planifiée reste en attente tant qu’un tour séparé n’a pas reçu une estimation de quota et une autorisation explicite. Les plans qui nécessitent des actions externes ou une modification sans tests restent en revue.
- Les images nécessitent un modèle dont le catalogue confirme la capacité image. Sur les modèles Ollama vérifiés, cette capacité est indisponible. L’extraction PDF exige une couche de texte et un `pdftotext` fonctionnel. Les formats XLS historiques et l’OCR sont hors du MVP.
- L’estimation de quota est une estimation manuelle. Les compteurs réellement reçus apparaissent dans le journal. Les Skills, MCP et sous-agents sont inventoriés, et l’activation de capacités supplémentaires se fait dans Codex natif.

## Reprise de la revue

La branche de revue rassemble les sources, les tests, le fichier de dépendances et l’interface web. Conservez les données d’exploitation sur le PC, notamment les bases SQLite, les exports de sessions, les pièces jointes, les dossiers de missions et de développement, les configurations privées et les sauvegardes. Avant une publication ultérieure, examinez le contenu indexé et contrôlez les secrets dans l’historique destiné au partage.

Utilisez ce checkpoint pour reprendre le contexte dans Codex ou ChatGPT. Pour tout changement soumis en revue, indiquez le SHA de départ, les fichiers touchés et les tests effectivement exécutés. MXC a été vérifié pour les précontrôles et les tests hors inférence. La génération d’un correctif et la validation d’un candidat réel par Codex restent à vérifier lors d’une mission expressément autorisée.
