# Checkpoint technique AIEOS

## Isolation MCP des processus Codex — décembre 2026

Base `05db401a52224243c541a94d683953d4b0da8bf3`. Le premier essai MXC sur la fixture de tarification a atteint le Coding Executor, puis Codex a refusé la configuration avec `invalid transport` avant la création d’un tour. Les originaux et la copie sont restés intacts.

### Cause reproduite

Avec le binaire Windows Codex 0.166.0 et un profil synthétique mixte HTTP/stdio, `exec --ignore-user-config` rejette l’ancienne table contenant seulement `enabled=false`. Une surcharge du seul champ `enabled` échoue également sur ce parcours. Dans App Server, qui conserve la couche utilisateur, les champs de transport sont hérités. Une table `mcp_servers={}` y conserve les deux serveurs actifs. Ces observations concordent avec les anomalies de validation de définitions partielles signalées en amont. [Surcharges CLI et recap](https://github.com/openai/codex/issues/53087) · [Validation d’un profil partiel](https://github.com/openai/codex/issues/63222) · [Ordre de fusion et configuration projet](https://github.com/openai/codex/issues/13076)

Une sonde témoin a aussi mesuré huit requêtes HTTP locales lors de `mcp list --json` avec un serveur synthétique actif. Aucune requête lors de `config/read` sur le même profil sans démarrer de session. Le prévol AIEOS utilise exclusivement `config/read` pour cet inventaire.

### Correction et preuves

Le prévol lit la configuration effective via App Server avant toute création de session. Il dérive seulement le nom et le type de transport des entrées. Il produit une surcharge par processus avec des définitions complètes, inertes et désactivées. Les valeurs de transport d’origine, les en-têtes et les secrets restent absents des arguments et des rapports. Une deuxième lecture native bloque l’exécution si un serveur reste actif, apparaît entre les deux lectures ou présente un transport inconnu. La session App Server vérifie encore son propre état effectif avant de démarrer une session. Le Coding Executor, la lecture par CLI et la sonde historique utilisent le même prévol. Les erreurs brutes de configuration sont masquées.

- Prévol natif sur quatre fixtures : aucun serveur, HTTP, stdio et mixte. La CLI corrigée a chargé la configuration puis s’est arrêtée sur une session de reprise inexistante. Aucun événement de tour. App Server a également ouvert une session synthétique éphémère sans démarrer de tour. Les témoins ont relevé zéro requête HTTP et zéro lancement stdio avec le correctif.
- Prévol natif avec la configuration installée : toutes les entrées effectives étaient désactivées par la surcharge. Aucun nom de serveur installé, URL ou secret n’a été conservé dans les résultats.
- Prévol MXC sur la fixture : lectures et écritures autorisées dans la copie, refus hors copie, deux tests rouges sur le défaut et deux tests verts sur la référence, originaux intacts. Aucun changement du profil MXC.
- Suite hors ligne : 187 tests réussis, dont les 184 existants. Trois régressions couvrent les transports inertes, le masquage des erreurs et l’arrêt du Coding Executor avant `exec` si le prévol échoue.

La commande `python -B benchmarks/mcp_preflight.py --installed` refait les vérifications sans tour de modèle et compare l’empreinte du fichier global sans l’afficher. Le prévol confirme le chargement et la configuration effective. Il ne valide pas un tour cloud de bout en bout. Le prochain tour MXC et la publication exigent des autorisations distinctes.

## V1.1 — Mémoire de projet et acceptation locale — 17 décembre 2026

Base `ea9366423012c70cb38e45ae52a238caf33016ec`. **GO pour l’usage quotidien local supervisé.** La validation de bout en bout du développement Codex sous MXC et le pilote cloud restent en attente d’autorisations distinctes.

### Architecture et confidentialité

L’historique immédiat reste dans les conversations. Les checkpoints restent dans LangGraph. Les souvenirs épisodiques (missions et résultats), sémantiques (connaissances et décisions) et procéduraux (méthodes) partagent une table dans SQLite. Chaque note est validée manuellement, avec source, date d’enregistrement et statut de preuve. Les réponses du modèle ne deviennent pas automatiquement des souvenirs.

L’isolation repose sur le projet enregistré et son chemin canonique. Une conversation source appartenant à un autre projet est rejetée. FTS5/BM25 recherche les versions actives. Remplacement, suppression et mise à jour de l’index sont transactionnels. Une synthèse en vol est écartée si les résultats changent avant son retour. Les signatures de secrets reconnues sont refusées à l’entrée. Le filtre ne peut pas identifier tout secret arbitraire. Les sources et la synthèse Ollama facultative restent dans le panneau mémoire, hors de l’historique envoyé aux moteurs. Un transfert choisi par l’utilisateur passe par le texte visible et l’autorisation Codex existante.

### Comparaison sur corpus indépendant

Douze requêtes, deux projets et quatre conversations fictives. Le témoin expose les notes déjà visibles dans la conversation active, sans recherche interconversation. La précision divise les résultats pertinents par quatre. Le rappel, la précision et le MRR portent sur les neuf questions annotées qui ont une réponse. L’exactitude extractive mesure si les premiers résultats correspondent à l’oracle, ou si la recherche s’abstient lorsque la réponse manque.

| Mode | Recall@4 | Precision@4 | MRR | Exactitude extractive | Latence médiane | Contexte estimé par requête |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mémoire active seule | 22,2 % | 5,6 % | 0,222 | 2/12 | 15,26 ms | 293 tokens |
| SQLite FTS5/BM25 | 77,8 % | 22,2 % | 0,778 | 10/12 | 15,88 ms | 181 tokens |
| Hybride et RRF | — | — | — | — | — | — |

Aucune fuite interprojet ni décision remplacée dans les résultats FTS5. Les deux échecs viennent de reformulations française et anglaise sans vocabulaire commun. Le benchmark de retrieval ne fait aucun appel modèle, donc zéro token effectivement injecté. Sur un contrôle séparé avec un souvenir fictif, Nemotron a cité la bonne source et répondu « 15 jours ». Un appel local, 213 tokens d’entrée, 24 de sortie et 1,562 s. La même question dans un projet vide a fait zéro appel.

SQLite 3.49.1 fournit FTS5. Le catalogue Ollama ne déclare aucun modèle d’embeddings parmi les quatre modèles locaux. NumPy, FAISS et Sentence Transformers sont absents de la venv. Pour une future comparaison CPU, le candidat MIT `intfloat/multilingual-e5-small` utilise des vecteurs de dimension 384 et son fichier de poids pèse 471 Mo. L’exécution avec Sentence Transformers implique notamment PyTorch et Transformers. Une recherche cosinus exacte via NumPy ou FAISS IndexFlatIP donnerait un témoin exhaustif à comparer avant toute indexation approximative. RRF devient mesurable avec deux classements réellement disponibles. Aucun téléchargement ou ajout de dépendance pour cette version. [Poids E5](https://huggingface.co/intfloat/multilingual-e5-small/blob/main/model.safetensors) · [Comparaison des index FAISS](https://github.com/facebookresearch/faiss/wiki/Faiss-indexes)

### Preuves d’acceptation et étapes cloud

- Migration testée sur une copie SQLite créée depuis la base réelle ouverte en lecture seule. Les lignes et le schéma précédents sont conservés. Les vérifications d’intégrité et de clés étrangères passent. La base de production n’a pas été migrée pendant les essais.
- Navigateur intégré sur deux projets fictifs. Ajout, recherche, synthèse citée, conservation après rechargement, remplacement et absence du résultat dans le second projet vérifiés. La suppression et le refus des secrets ont également été testés hors ligne.
- La suite hors ligne passe 184 tests en 84,351 s, dont les 180 existants. Les quatre nouveaux tests couvrent le cloisonnement et les versions, les secrets et la provenance, la migration et la synthèse isolée. La syntaxe JavaScript et la comparaison simulée du pilote ont été vérifiées séparément.
- Prévol MXC réel sans tour cloud. Droits internes et refus externes confirmés, deux tests rouges sur le défaut connu et verts sur la référence, originaux intacts et connexion ChatGPT confirmée. À 10:23 UTC, les fenêtres affichaient 79 % et 20 % restants, avec une hypothèse manuelle de 1 % admissible et une réserve de 10 %. Ce relevé ne mesure aucune consommation. Refaire le prévol avant l’unique tour MXC autorisé, en partant des empreintes annoncées.
- Pilote apparié préparé sur quatre cas du corpus existant. Explication technique, recherche de code, analyse de document et délégation complexe. Modèle et effort Codex identiques dans les deux bras sur les cas comparables. Plafond d’un tour cloud par cas et par bras. La comparaison cloud et l’ouverture de la session native issue de l’essai MXC restent à exécuter après autorisation. Pour imposer MXC au seul essai sans changer la configuration, réutiliser `aieos_coding.run` avec `mode_reader=lambda: 'mxc'`, `scoped=True`, les empreintes du prévol et les instructions approuvées. Garder le consentement aux lectures élargies désactivé.

## Mise en service supervisée — 17 décembre 2026

Base publiée `b3437b9bf7a08af3d1c2488c2a09a8c7efa3e74e`. **GO pour le travail local supervisé et la revue manuelle des candidats. NO-GO pour déclarer le développement cloud MXC validé de bout en bout.** Les mesures de cette section proviennent de données fictives, sauf le diagnostic des bases et les métadonnées du compte.

### Routage et continuité

- Auto privilégie Nemotron 3 Nano 4B pour le texte et Qwen3.5 4B pour la vision et les corrections locales ciblées. Les capacités du catalogue conditionnent la sélection. Qwen3 reste disponible manuellement. Une correction complexe ne propose le développement Codex que si le catalogue confirme un modèle compatible. Les opérations déterministes et l’autorisation Codex existante sont conservées.
- Un changement de sujet réel dans le navigateur a reproduit la réponse précédente. Renforcer la consigne système seule n’a pas suffi. AIEOS envoie maintenant les tours conversationnels récents comme messages utilisateur et assistant séparés. Sur Ollama, Nemotron a produit le code demandé, répondu ensuite sur la forêt puis retrouvé `VERVEINE-27`. Le rappel est revenu sous forme de bloc de code malgré la consigne de format. Le contrôle confirme le changement de sujet et la mémoire sur ce cas, avec une erreur de format résiduelle.

### Mesures et décision sur le contexte

Sur Ollama 0.40.22, le passage Auto a réussi **7 cas sur 7** selon leurs critères observables. La recherche Python a pris 0,349 s et aucun appel modèle. Les six autres cas ont fait un appel chacun. Le passage cumule 29,704 s et 1 123 tokens d’entrée pour 95 de sortie. Les relevés système ont culminé à 21 000 Mio de RAM et 3 955 Mio de VRAM. Ollama a indiqué un placement intégral des deux modèles sélectionnés sur le GPU. La conversation initiale a pris 10,377 s, le rappel avec le modèle déjà utilisé 0,987 s. Les prompts et les conditions de chargement différaient. L’écart ne mesure donc pas isolément un effet à froid. La capture d’écran a été lue correctement. La correction sur copie a produit un candidat avec tests indépendants réussis et originaux intacts.

| Structure | Rappel à 3 actuel / graphe | Précision à 3 actuel / graphe | Octets de sources actuels / graphe |
| --- | ---: | ---: | ---: |
| Plate, six requêtes | 0,75 / 1,00 | 0,33 / 0,44 | 946 / 1 558 |
| Paquet imbriqué, trois nouvelles requêtes | 0,72 / 0,72 | 0,44 / 0,44 | 309 / 719 |

Temps de sélection du témoin après indexation de 1,7 à 2,4 ms, contre 237 à 270 ms par scan actuel. L’index coûte respectivement 294 et 327 ms. Les octets représentent les fichiers classés complets, avant génération. Le témoin ne résout pas correctement les imports relatifs et perd une dépendance du paquet. Avec le surcroît de volume et ce défaut, le graphe et la mise en cache de son index restent hors du parcours principal. Les exclusions Git ont été vérifiées sur les deux structures. Le corpus d’intentions établi donne 34/34 au routeur actuel.

### Preuves d’exploitation

- **Réel, navigateur intégré.** Collage de texte, copie de réponse et copie individuelle du bloc de code, collage, prévisualisation et retrait d’une image, bascule Auto → Ollama manuel, rechargement de l’historique et compteurs observés. Une génération longue a affiché du texte avant la fin. Le bouton Arrêter a produit un statut Annulée et le texte partiel est resté visible.
- **Réel, Windows.** Détection du binaire Codex, Python 3.12.10, `pip check` OK, catalogue Ollama et contrôle SQLite des bases conversations et LangGraph OK. Sur une base fictive, une seconde instance a été refusée sur un autre port. Arrêt, copie à froid, réouverture et lecture de la conversation et de sa pièce jointe ont réussi.
- **Réel, MXC sans inférence.** Lecture et écriture internes vérifiées, lecture et écriture hors copie refusées. Les deux tests ont échoué avec l’addition connue et réussi avec la multiplication de référence. Originaux intacts. Authentification ChatGPT confirmée. À 09:41 UTC, les fenêtres observées affichaient 94 % et 22 % restants. L’estimation manuelle de 1 % était admissible avec 10 % de réserve. Le quota doit être relu au moment d’une éventuelle exécution.
- **Tests hors ligne.** 180 tests réussis en 60,032 s, dont les 178 existants. Les deux ajouts contrôlent la sélection des modèles et les rôles des messages après changement de sujet. Les parcours Codex simulés couvrent les autorisations et refus, le passage d’un plan de Python à Codex, l’absence de rejeu d’un tour cloud interrompu, la reprise et l’identifiant transmis au lien natif. L’ouverture d’une nouvelle session Codex réelle issue d’un candidat MXC et l’application d’un candidat dans les originaux restent à vérifier séparément. Le parcours validé permet de produire le diff et de le revoir manuellement.

### Restant à autoriser

Le manifeste final et les fixtures ont été générés et le comparateur a été vérifié sur des résultats simulés. Il couvre 13 cas par condition, sépare les passages à froid et à chaud et conserve les observations de quota par fenêtre. Le tour de développement MXC et les deux branches du benchmark cloud attendent leur autorisation respective. Aucun tour cloud exécuté pendant cette mission. Une fois autorisé, le tour MXC doit utiliser les deux fichiers synthétiques annoncés par le prévol et conserver reçu, diff, test indépendant et identifiant de session.

## Inférence locale adaptative et fiabilité V1 — 17 décembre 2026

Base `54911c7089f9435a7e3059b87543c294439485a0` sur `review/conversational-mvp`. Windows, Ollama 0.40.22, RTX 3050 Laptop 6 144 Mio. La découverte locale a confirmé texte, outils et réglage du raisonnement sur les trois modèles. Seul `qwen3.5:4b` déclarait la vision. OpenCode reste expérimental. Les échecs d’outils et l’analyse erronée signalés par l’utilisateur pour Codex OSS + Nemotron 32K motivent son exclusion du parcours de production.

### Décisions d’inférence

- Le serveur choisit par défaut 4 096, 8 192 ou 16 384 tokens selon le volume soumis, le maximum déclaré, la RAM disponible, la VRAM libre et la part du modèle déjà chargée. Les paliers supérieurs exigent une marge mémoire. Une mesure absente ramène le choix automatique à 4 096. L’option `--local-context` fixe la fenêtre dans la limite du modèle. La sélection manuelle d’effort a priorité. La taille estimée reste heuristique, en particulier pour les images et les documents compressés.
- Le gestionnaire demande le raisonnement désactivé si possible. Les plafonds de base distinguent compression (360), extraction (448), édition (600), synthèse (896) et réponse finale (1 024). Le mode avec raisonnement augmente le budget partagé dans la limite de la fenêtre. L’effort demandé et les indicateurs reçus sont consignés séparément. La génération peut utiliser son plafond avant d’avoir émis du texte. Un seul nouvel essai à budget augmenté est possible après troncature avec contenu exploitable. L’arrêt demandé, le flux rompu, la sortie vide ou l’édition tronquée sans début de JSON coupent cette reprise. Une compression sans réduction s’arrête.
- Les sources Python fournies sont analysées sans import. Les expressions de retour simples, les comparaisons avec zéro et les lignes correspondantes servent de preuves. Une référence hors périmètre ou une contradiction reconnue fait passer le résultat en revue. Le contrôle des phrases est partiel et peut manquer des paraphrases ou signaler des cas ambigus. Les sources inchangées et la fin de génération ne certifient pas l’analyse. Les notes et résultats intermédiaires sont conservés et le parcours Codex exige un consentement distinct.
- Le premier essai d’exploration de Qwen3.5 ne sélectionnait aucune source quand le vocabulaire du projet différait de la demande. Une exploration sans correspondance et sans chemin imposé peut désormais utiliser jusqu’à quatre modules Python après les exclusions Git et les contrôles de confidentialité. Une source demandée introuvable est signalée explicitement.

### Mesures locales

Les deux tours historiques Qwen3.5 portaient sur 3 261 octets de source et 345 octets de prompt. La base confirme deux sorties tronquées à 320 puis 1 365 tokens lors du premier essai, puis 1 021 tokens d’entrée et 760 de sortie en un appel. Les durées de 90 s et 33 s proviennent de l’utilisateur. Deux paramètres ayant changé ensemble, leur effet individuel reste indéterminé.

Trois épreuves indépendantes de Calisson mesurent une lecture de code à choix fermé, le respect d’une consigne et l’abstention devant une donnée absente. Même température, mêmes prompts, 384 tokens de sortie maximum et trois appels par ligne. La durée cumulée peut inclure le chargement ou le redimensionnement du modèle. Une seule passe par réglage. La colonne « erreurs » compte les contradictions explicites détectées par l’oracle. Une sortie tronquée est un échec distinct.

| Modèle | Contexte | Raisonnement demandé | Réussites | Erreurs | Troncatures | Entrée / sortie | Durée |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| Nemotron 3 Nano 4B | 4 096 | off | 3/3 | 0 | 0 | 421 / 10 | 10,12 s |
| Nemotron 3 Nano 4B | 8 192 | off | 3/3 | 0 | 0 | 421 / 10 | 1,55 s |
| Nemotron 3 Nano 4B | 8 192 | on | 3/3 | 0 | 0 | 421 / 324 | 16,26 s |
| Qwen3 4B | 4 096 | off | 2/3 | 0 | 1 | 394 / 982 | 31,62 s |
| Qwen3 4B | 8 192 | off | 1/3 | 0 | 2 | 394 / 1 000 | 25,43 s |
| Qwen3 4B | 8 192 | on | 2/3 | 0 | 1 | 394 / 982 | 30,55 s |
| Qwen3.5 4B | 4 096 | off | 2/3 | 1 | 0 | 403 / 9 | 10,48 s |
| Qwen3.5 4B | 8 192 | off | 2/3 | 1 | 0 | 403 / 9 | 1,43 s |
| Qwen3.5 4B | 8 192 | on | 1/3 | 0 | 2 | 397 / 1 148 | 42,06 s |

Tous les modèles ont réussi la conversation courte et la recherche de fonctions. Cette dernière est passée par Python sans inférence. Le cas outil exigeait une lecture effectivement tracée et le marqueur exact. Nemotron a réussi en trois appels, Qwen3.5 en deux et Qwen3 a atteint la limite en un appel. Qwen3.5 a correctement lu le compteur demandé sur une capture synthétique Windows en 21,96 s. Les deux autres modèles ont été exclus de cette épreuve par leur catalogue. Les mesures de pics du premier passage étaient incomplètes. La seconde série utilise un échantillonnage direct indépendant du relevé de processus PowerShell.

La seconde série a repris les trois tâches avec la même version du parcours de sélection et de validation, à 8 192 tokens avec raisonnement demandé sur `off`. Les pics concernent le système entier pendant les essais, chargement compris. Les relevés `/api/ps` après les analyses indiquent 100 % du modèle en VRAM pour chacun. La RAM des processus individuels n’a pas pu être mesurée de manière fiable.

| Modèle | Exploration | Correction protégée | Analyse | Appels | Entrée / sortie | Durée cumulée | Pics RAM / VRAM (Mio) | Pic GPU |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| Nemotron 3 Nano 4B | Réussie | Remplacement refusé | Réussie | 3 | 1 712 / 86 | 19,65 s | 15 271 / 3 919 | 95 % |
| Qwen3 4B | Réussie | Sortie tronquée | Réussie | 5 | 2 664 / 4 602 | 124,19 s | 15 740 / 3 954 | 98 % |
| Qwen3.5 4B | Référence hors périmètre | Tests réussis | Réussie | 3 | 1 454 / 145 | 28,29 s | 15 289 / 4 052 | 90 % |

Le fichier de contrôle était une copie de `benchmarks/pair_score.py`. Les trois modèles ont donné la bonne réponse au choix fermé sur `read_results()`. L’AST relève la liste renvoyée ligne 56 et la comparaison `seconds < 0` ligne 51. Un test indépendant exécute la fonction sur des données synthétiques et vérifie l’acceptation de zéro et le rejet de –1. Qwen3 a eu besoin de deux appels pour ce cas. La correction Qwen3.5 a réussi les tests indépendants sur copie. Les originaux des trois essais sont restés identiques. La première tentative d’édition Qwen3 avait dépensé 600 puis 1 200 tokens sans proposition exploitable. Après ajout du contrôle de début de JSON, la seconde s’est arrêtée à 600. Les contrôles automatiques couvrent des faits précis et ne mesurent pas toutes les hallucinations.

### Reproduction et suivi facultatif

Exécuter `python -B benchmarks/agents.py --engine aieos --matrix --model qwen3.5:4b` avec le Python de l’environnement du projet, puis remplacer le nom par `qwen3:4b` et `nemotron-3-nano:4b`. Le programme écrit des lignes JSON et une synthèse par configuration. Il utilise des copies temporaires et le catalogue Ollama local. La comparaison fait varier séparément la fenêtre et le raisonnement sur les trois cas de contrôle. Les autres épreuves passent à 8 192 avec raisonnement désactivé. Hors matrice, `--case analyse` utilise le choix de fenêtre du serveur. Les temps incluent le démarrage à froid lorsqu’il intervient. Comparer les mêmes cas, versions, plafonds et conditions de chargement lors des régressions.

La collecte est manuelle et locale. `python -B benchmarks/feedback.py --record ID_DU_TOUR --outcome corrected` étiquette un tour terminé dans `aieos_feedback.sqlite3`, ignoré par Git. Les autres étiquettes sont `successful` et `failed`. Une nouvelle évaluation remplace la précédente pour le même tour. `--export` écrit des métriques et catégories sans identifiant, chemin, prompt, réponse, pièce ni code. Les compteurs proviennent des événements observés et peuvent être incomplets. Ce schéma permet de sélectionner localement les cas à reproduire sur des exemples synthétiques pour un futur jeu anonymisé. Aucun entraînement, aucun téléchargement de modèle et aucun tour cloud de benchmark.

Validation supplémentaire en mode adaptatif avec Qwen3.5 déjà chargé sur la question à choix fermé. Le gestionnaire a choisi 8 192 tokens, effort `off`, plafond 1 024, un appel, 1 121 tokens en entrée et 5 en sortie, sans fragmentation. Temps observé de 4,14 s sur ce cas court. Le prompt et le format de réponse diffèrent de l’essai libre initial de 33 s.

La suite hors ligne a réussi les **178 tests** en 53,00 s, dont les 172 tests historiques. Sous Windows, le test HTTP d’interruption reconnaît désormais la réinitialisation TCP du pair et la fin de flux. Les six répétitions ciblées de ce test ont réussi. `node --check web/app.js` et `git diff --check` ont réussi.

## Finalisation de l’interface et de l’intégration Codex

Base `9c33ff49cd7fb2e469178d82c044fbee0f2a532c`. L’interface existante conserve le flux de réponse, le journal, LangGraph et SQLite. Elle permet de copier le Markdown d’une réponse ou un bloc de code, de coller du texte ou une image PNG/JPEG, de joindre des fichiers par sélection ou glisser-déposer, et de prévisualiser ou télécharger les pièces. Les formats documentaires pris en charge réutilisent l’extraction locale existante. Certains PDF dépourvus de couche texte restent téléchargeables. Les aperçus de texte et le HTML des réponses sont affichés sous forme de texte ou de nœuds DOM avec liens HTTP(S) contrôlés.

- L’édition d’un prompt ajoute un tour et conserve l’original. La régénération rejoue les demandes admissibles en lecture seule, avec contrôle d’empreinte des sources. Pour Codex, elle crée une demande soumise à une nouvelle autorisation et au contrôle du quota. Les tours d’édition de code, de délégation de plan et de reprise native sont exclus. La recherche retrouve les titres et les prompts. La suppression confirmée retire la conversation de SQLite et conserve les rapports, les checkpoints et les sessions natives indépendants.
- Le flux respecte la position de lecture et l’activité réelle est consultable dans chaque tour. L’arrêt annule une demande en file, ferme une connexion de génération Ollama ou envoie `turn/interrupt` avec les identifiants du tour et de la session App Server. Le statut Codex attend `turn/completed` avec l’état `interrupted`. Les étapes Python, les précontrôles et le développement via `codex exec` restent sans commande d’arrêt pendant leur exécution. [Codex App Server](https://learn.chatgpt.com/docs/app-server)
- Les capacités texte, vision, outils et raisonnement suivent les métadonnées du moteur. Une pièce image filtre les modèles sur la vision déclarée. `Auto` et les sélections manuelles restent disponibles. OpenCode reste dans le banc d’essai. Aucune nouvelle dépendance ni nouveau modèle.
- Sur Windows, le détecteur partagé privilégie le binaire de l’installation npm `@openai/codex` lorsque les versions du lanceur, du paquet natif et du binaire correspondent. Il contrôle le format exécutable, écarte les copies du dépôt et les dossiers résiduels `.codex-*`, puis peut utiliser un binaire natif présent dans le PATH. Ces vérifications portent sur l’installation et la version. La compatibilité sans environnement, la connexion ChatGPT, les contrôles de quota et le sandbox continuent de conditionner les missions. La préférence d’ouverture native se règle dans le dialogue d’autorisation et utilise l’identifiant UUID de la session observée. [Résolution du binaire dans le SDK Codex](https://github.com/openai/codex/blob/main/sdk/typescript/src/exec.ts)

### Contexte du tour Codex observé

Le tour réel signalé par l’utilisateur avec `gpt-6-sol` et l’effort `medium` est retrouvé dans la base locale. L’aperçu de **165 tokens estimés** concernait les 320 caractères du prompt. Le transport App Server a également reçu deux sources dont les copies conservées totalisent **5 836 octets**, soit **2 919 tokens estimés** par l’heuristique AIEOS. Le périmètre comportait un fichier d’instructions globales. La demande n’avait aucune pièce jointe et démarrait une nouvelle session. Les compteurs Codex conservés indiquent **18 376 tokens d’entrée**, dont **0 en cache**, et **549 en sortie** pour un tour cloud et zéro appel Ollama.

App Server fournit le total observé et les tokens en cache. La part exacte des sources, des instructions et du contexte ajouté par Codex reste inconnue. Le journal distingue désormais les estimations du prompt, du message préparé, des sources et des pièces texte, ainsi que le nombre d’images et de fichiers d’instructions et l’éventuelle reprise de session. La sérialisation des sources et des pièces est plus compacte, et le chemin CLI consulte le manifeste déjà présent dans sa copie. Les instantanés de quota à 38 % et 39 % sont des relevés de fenêtre. Ils ne mesurent pas la consommation de ce tour.

| Validation | Résultat observé |
| --- | --- |
| Suite hors ligne | 172 tests réussis, dont les 167 historiques. Les scénarios ajoutés couvrent l’édition, la recherche et la suppression, la régénération avec contrôle des sources et consentement, le refus de rejouer une édition, la fermeture du flux Ollama sur HTTP local et la correspondance des paquets npm. Le test App Server vérifie aussi la commande d’arrêt et son état terminal. |
| Navigateur intégré | Sur une instance temporaire et des fournisseurs simulés, vérification d’un fragment avant réponse finale, du maintien du défilement dans l’historique, du Markdown, de la copie, du collage texte et PNG, du filtre vision, de l’aperçu et du retrait de l’image, de l’édition et de la régénération, de la gestion des conversations, de l’activité, du lien natif et de l’arrêt App Server. |
| Codex installé | Le binaire npm `0.166.0` a été résolu sans changement de PATH et a passé `login status` (ChatGPT) et `supports_no_environment`. L’ouverture du lien et l’arrêt Codex ont été vérifiés avec les événements simulés. Aucun nouveau tour cloud. |

## Évaluation Build vs Reuse

Base 438f34bf5742ab817e56c0834a29d9c94df2966a. Le [rapport Build vs Reuse](BUILD_VS_REUSE.md) consigne les versions, licences, mesures et décisions. OpenCode 2.5.1 a été testé à part avec Nemotron dans MXC et un relais Ollama local. Son édition sur copie a passé deux tests indépendants, mais les huit commandes du premier passage ont dépassé leur délai de sortie. Il reste à l’étape du banc d’essai. AIEOS a validé six cas sur huit sur le dépôt de contrôle.

Semantic Router, Aider et RouteLLM ne sont pas des dépendances produit. Les expérimentations réutilisent leurs méthodes sur un corpus bilingue et un dépôt fictif. Le comparateur apparié prépare les mesures AIEOS/Codex sans lancer d’inférence cloud. La suite de non-régression compte 167 tests réussis.

## Correction du routage conversationnel

Base `fa579259138953ec04f8134c01e61b72b32113a3`. Le correctif local `AIEOS_conversation_fix.patch` traitait quelques formulations exactes, tandis que l’aperçu web lançait encore la recherche de fichiers. L’intention est maintenant évaluée avant la sélection. L’aperçu travaille sur le message et les fichiers déjà sélectionnés. La recherche dans le dépôt commence à l’envoi si la demande en a besoin.

- Les salutations et les questions sur les capacités utilisent une réponse directe. Les questions générales utilisent normalement un seul appel Ollama, avec un extrait récent de la conversation et aucun fichier du projet. Une suite ambiguë à une mission de projet peut utiliser une décision Ollama supplémentaire bornée à 32 tokens de sortie. Ce contrôle reçoit le message, un extrait de la demande précédente et les noms de sources. Une décision incertaine reste en conversation.
- Les recherches de fonctions Python donnent les noms et lignes observés dans l’arbre syntaxique. Une demande de correction sur copie exige une cible et des tests. Si l’utilisateur évoque une architecture complexe sans préciser laquelle, AIEOS demande le périmètre. Une analyse de projet complexe peut préparer Codex, avec le budget, le périmètre et les résultats pertinents présentés avant l’autorisation. Les sources déjà sélectionnées restent soumises au contrôle d’empreinte.

| Validation | Résultat observé |
| --- | --- |
| Suite de non-régression | 167 tests hors ligne. Couverture du routage général, de l’aperçu sans lecture ni inférence, des fonctions du projet, de la correction sur copie et de l’autorisation Codex simulée. |
| Deux formulations sur les capacités | Réponse directe, aucun fichier sélectionné, zéro appel modèle. |
| Nemotron 3 Nano local | Définition du machine learning, distinction RAG et fine-tuning, puis application de cette distinction à des sujets de cours. Un appel par tour, aucun fichier du projet et respectivement 6, 7 et 6 fragments publics émis. |
| Navigateur intégré | Réponse d’accueil immédiate et début de la réponse Ollama affiché avant la fin du tour. Les deux réponses sont revenues après rechargement. |
| Recherche de fonctions sur le dépôt réel | Python a retrouvé des déclarations de routage avec leurs lignes, sans appel modèle. |

Les limites de l’inférence de contexte restent explicites. Un message de projet sans cible identifiable peut demander une précision, et la recherche déterministe de fonctions couvre les sources Python. La validation n’a déclenché aucune inférence cloud.

## Stabilisation du 16 décembre 2026

Stabilisation du 16 décembre 2026 à partir de `3fb26cf1f7b845bdd6f38b995db75caf9a68e57a`, branche `review/conversational-mvp`.

## Stabilisation des agents

- **Contexte et routage.** La sélection automatique combine la liste Git des fichiers suivis ou non ignorés, une vérification des exclusions pour les fichiers suivis eux-mêmes, le filtre de confidentialité et le classement des chemins, déclarations et imports. Les anciens `codex_probe_*.json` et `codex_run_*.json` sont exclus. Les inventaires structurels, recherches littérales, comparaisons et commandes Git de lecture dédiées s’exécutent avec Python. Un audit qualitatif peut ajouter une synthèse Ollama ou proposer Codex directement lorsque le contexte est trop large, avec estimation et consentement. Une interdiction explicite empêche la préparation d’un appel cloud et la délégation du plan.
- **Exécution locale.** Nemotron et Qwen restent dans le catalogue existant. Ollama peut proposer un seul remplacement littéral dans un petit fichier Python si l’utilisateur demande une copie protégée et fournit des tests. Python valide le remplacement et la syntaxe. Le Coding Executor exécute les tests indépendants sous le profil Windows restreint, compare les originaux et conserve le diff et le reçu. Si le profil restreint échoue, le candidat local reste bloqué. Les commandes générales et les modifications automatiques des originaux restent hors de ce parcours.
- **Conversation.** Ollama transmet le contenu public de son flux. App Server transmet les fragments `item/agentMessage/delta` du tour courant et le texte final des messages observés. Codex CLI est consommé en JSONL et affiche les messages à leur arrivée, notamment lorsque l’item est terminé. Le journal projette les événements de commande, de fichiers, de tests et d’agents disponibles. Le lien natif utilise l’identifiant de session reçu. L’interface rend les tableaux, titres, listes et blocs de code en construisant du DOM à partir de texte. [Codex App Server](https://learn.chatgpt.com/docs/app-server) · [Codex CLI en mode non interactif](https://learn.chatgpt.com/docs/non-interactive-mode#make-output-machine-readable) · [Ollama Chat API](https://docs.ollama.com/api/chat)
- **Reprise et mesures.** Un échec local indique la cause observable et autorise au plus un essai automatique supplémentaire avec un plafond borné. Les fragments valides, les plans et les événements restent sur disque. Une reprise locale explicite vérifie les SHA des sources et reprend les pièces initiales. L’escalade prépare un tour Codex distinct avec les résultats partiels à examiner et le périmètre affiché avant consentement. La file SQLite garde un seul tour actif par conversation et ne rejoue pas un tour cloud interrompu. Le journal distingue les appels locaux, les tours cloud, les opérations Python, les réutilisations, les échecs et les reprises. Les tokens affichés sont ceux reçus des fournisseurs. Le contrôle des sources, le diff et les tests sont consignés comme preuves de qualité.

| Vérification du 16 décembre | Résultat observé |
| --- | --- |
| Suite hors ligne | 163 tests, dont les scénarios de sélection Git, contexte d’architecture, référence inventée, reprise locale, autorisation et candidat protégé. |
| Demande d’architecture sur le dépôt réel | Python a retenu `aieos_orchestrator.py`, `aieos_graph.py`, `aieos_planner.py` et deux dépendances. Une opération déterministe, zéro appel Ollama, zéro tour cloud. |
| Ollama local réel | Une première synthèse Nemotron en streaming a terminé en un appel, avec 823 tokens en entrée et 274 en sortie, mais a cité un fichier inexistant. Le parcours final distingue désormais la vue structurelle Python et contrôle les références de la synthèse. |
| Correction réelle sur copie de démonstration | Un appel Ollama, 131 tokens en entrée et 23 en sortie. Le test après remplacement a réussi sous sandbox Windows, le diff existe et le fichier original est resté identique. Zéro tour cloud. |
| Navigateur intégré | Texte simulé affiché en cours de tour, puis titre, tableau et bloc de code visibles. La réponse est retrouvée après rechargement depuis la conversation sauvegardée. |
| Codex installé | `codex-cli 0.178.0-alpha.5`. Les notifications App Server, l’isolation des autres tours et l’absence de raisonnement dans les événements publics sont couvertes hors ligne. |

Les imports décrivent des dépendances statiques et la sélection reste bornée. La conformité des références d’une synthèse ne prouve pas chacune de ses conclusions. Le journal montre l’activité des agents uniquement quand le transport la signale. L’adaptateur App Server de lecture conserve son mode sans environnement. Le streaming Codex réel, l’activité native d’un sous-agent et l’ouverture native pendant un nouveau tour restent à vérifier lors d’une mission autorisée. Une opération cloud déjà partie et interrompue doit être examinée avant une nouvelle demande.

## Parcours opérationnels

- L’interface web permet de choisir un projet, de poursuivre une conversation, de joindre des fichiers et de suivre le journal d’exécution. La base SQLite des conversations conserve les pièces jointes, résultats, autorisations et événements. LangGraph réutilise sa base de checkpoints.
- Le routage Auto utilise Python pour les opérations déterministes prises en charge. Il tient compte de la vision, des tests disponibles et de la taille du contexte pour proposer Ollama ou Codex. Une estimation de quota et une autorisation distincte restent nécessaires avant Codex. Sans estimation, une demande complexe reste locale avec une limite signalée.
- La sélection du contexte combine les noms de fichiers explicitement mentionnés et un inventaire déterministe du dépôt. Elle classe les chemins, les déclarations de fonctions et classes, et un extrait du contenu selon les termes de la demande. Elle écarte les dossiers privés, liens et jonctions, et limite la sélection automatique à huit fichiers. Pour une modification, les tests découverts sont séparés des fichiers modifiables.
- Les plans peuvent enchaîner Python, Ollama et Codex. Les résultats déterministes et locaux sont enregistrés dans le plan. Une demande de délégation d’une tâche Codex crée un tour en attente d’autorisation avec le prompt, le fichier et les résultats transmis affichés dans la conversation. Après la réponse Codex, les étapes Python ou Ollama dépendantes reprennent et les résultats sont enregistrés. Aucun appel cloud n’a lieu lors de la planification ou avant l’autorisation du tour.
- Le prompt original, les conversations, les checkpoints LangGraph des tours locaux, les journaux, les reçus et les liens Codex natifs sont conservés. Le journal `Efficacité` et le résultat de chaque tour indiquent le nombre d’appels évités par Python, les utilisations du cache et les compteurs de tokens effectivement reçus. Les estimations de quota restent distinctes de ces compteurs.
- Les missions Codex passent par un écran d’autorisation et un contrôle de quota. Une demande bloquée reste en attente. Les identifiants de session observés alimentent le lien d’ouverture dans Codex. Le Coding Executor prépare un diff sur des copies et vérifie le candidat avec des tests indépendants.

## Preuves de validation du checkpoint du 15 décembre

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
- La recherche automatique classe jusqu’à 500 chemins et utilise les 12 premiers Ko pour le classement. Hors dépôt Git, le parcours de découverte descend jusqu’à quatre niveaux. Elle peut manquer une relation sans indice lexical ou statique. L’utilisateur peut choisir les fichiers manuellement. Une tâche Codex planifiée exige une estimation et une autorisation explicite dans un tour séparé.
- Les images nécessitent un modèle dont le catalogue confirme la capacité image. Sur les modèles Ollama vérifiés, cette capacité est indisponible. L’extraction PDF exige une couche de texte et un `pdftotext` fonctionnel. Les formats XLS historiques et l’OCR sont hors du MVP.
- L’estimation de quota est une estimation manuelle. Les compteurs réellement reçus apparaissent dans le journal. Les Skills, MCP et sous-agents sont inventoriés, et l’activation de capacités supplémentaires se fait dans Codex natif.

## Reprise de la revue

La branche de revue rassemble les sources, les tests, le fichier de dépendances et l’interface web. Conservez les données d’exploitation sur le PC, notamment les bases SQLite, les exports de sessions, les pièces jointes, les dossiers de missions et de développement, les configurations privées et les sauvegardes. Avant une publication ultérieure, examinez le contenu indexé et contrôlez les secrets dans l’historique destiné au partage.

Utilisez ce checkpoint pour reprendre le contexte dans Codex ou ChatGPT. Pour tout changement soumis en revue, indiquez le SHA de départ, les fichiers touchés et les tests effectivement exécutés. MXC a été vérifié pour les précontrôles et les tests hors inférence. La génération d’un correctif et la validation d’un candidat réel par Codex restent à vérifier lors d’une mission expressément autorisée.
