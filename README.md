# AIEOS

AIEOS est un assistant d’ingénierie conversationnel pour Windows. Il conserve ses conversations, pièces jointes, événements et résultats sur le PC.

## Lancer AIEOS

Depuis PowerShell, lancez AIEOS avec l’environnement Python du projet.

```powershell
.\.venv\Scripts\python.exe -B aieos_web.py serve
```

Le serveur ouvre [AIEOS dans le navigateur](http://127.0.0.1:8765/). L’option `--no-browser` laisse le choix du navigateur. `Ctrl+C` ferme le serveur après la mission active. Une deuxième instance sur la même base est refusée, même avec un autre port. En cas de conflit avec une autre application sur le port 8765, utilisez `--port 8766`.

Le catalogue est détecté automatiquement. Si le diagnostic signale qu’Ollama est arrêté, démarrez-le dans un second terminal, puis actualisez les moteurs dans AIEOS. Les modèles doivent déjà être installés.

```powershell
$env:OLLAMA_NO_CLOUD = '1'
ollama serve
```

Pour vérifier la venv, les bases existantes, les modèles locaux et la détection du binaire Codex, utilisez le diagnostic sans inférence.

```powershell
.\.venv\Scripts\python.exe -B aieos_web.py doctor
.\.venv\Scripts\python.exe -m pip check
```

La lecture directe et le comptage CSV fonctionnent aussi sans Ollama. En cas de catalogue Codex vide, vérifiez que l’installation native ou npm est valide et que la connexion ChatGPT est active.

## Parcours de travail

- Choisissez un projet dans la barre latérale. Le bouton `+` enregistre un dossier absolu dans le Project Registry existant.
- Écrivez une demande. **Auto** choisit Python pour une lecture exacte prise en charge, Ollama pour une analyse locale ou un candidat Codex pour une demande de modification accompagnée de fichiers et de tests explicites.
- Auto privilégie Nemotron 3 Nano 4B pour le texte et Qwen3.5 4B pour la vision et les corrections ciblées sur copie. Qwen3 4B reste sélectionnable manuellement. La politique dépend des modèles disponibles et de leurs capacités déclarées.
- Joignez des fichiers par le bouton ou par glisser-déposer. **Fichiers du projet** permet de choisir les sources. Une demande locale peut aussi nommer un chemin de projet relatif.
- **Manuel** permet de choisir Ollama, Codex en lecture ou le Coding Executor. Le catalogue découvert fournit les modèles et efforts disponibles. Renseignez l’estimation de quota et la réserve dans les paramètres avancés pour une mission Codex.
- L’écran d’autorisation Codex présente le périmètre de la demande, y compris les instructions globales Codex chargées. L’exécuteur vérifie ce périmètre et les fenêtres de quota avant l’inférence. Une mission bloquée par le quota reste en attente et peut être revérifiée sur demande.
- Le journal affiche les étapes et mesures effectivement reçues. Dès que Codex fournit un identifiant de session, **Ouvrir dans Codex** ouvre la session native. Une session de lecture terminée peut aussi être poursuivie depuis AIEOS, sur autorisation.
- Le mode développement travaille sur des copies de fichiers Python à la racine, lance les tests indépendants, vérifie les originaux et fournit le diff du candidat.

## Données et limites

- `aieos_conversations.sqlite3` contient les conversations, fichiers joints, résultats, autorisations et événements. Les checkpoints LangGraph restent dans `aieos_graph.sqlite3`. Les plans, rapports et copies Codex utilisent les dossiers existants. Ces données sont privées et stockées localement en clair.
- Les prompts originaux sont conservés jusqu’à 256 Kio par demande. AIEOS estime les tokens, fragmente les sources, compresse l’historique au besoin et journalise ces opérations. Les synthèses restent probabilistes. Les mesures affichées dépendent des champs renvoyés par le moteur. La fenêtre locale est adaptative. `--local-context 4096`, `8192` ou `16384` permet de fixer sa taille dans la limite déclarée du modèle.
- Les pièces jointes sont limitées à huit fichiers, 8 Mio par fichier et 20 Mio par demande. AIEOS lit les textes UTF-8, le code, CSV/TSV, XLSX et DOCX. Il inventorie les ZIP et lit leurs entrées texte sans extraire l’archive sur disque. Les PDF nécessitent un `pdftotext` fonctionnel et une couche de texte. Les fichiers XLS historiques et l’OCR ne sont pas pris en charge.
- Les images PNG et JPEG sont envoyées uniquement à un modèle dont le catalogue indique la capacité image. Codex demande une autorisation distincte pour la demande contenant les images.
- Les missions Codex présentent une estimation manuelle et une réserve, distinctes des mesures observées. Le mode développement utilise un profil Windows limité à la copie de travail et au runtime Python. Si le contrôle de lecture échoue, le développement s’arrête avant l’inférence. Avec le backend Windows `unelevated`, l’analyse en lecture passe par Codex App Server sans environnement d’exécution, avec les sources autorisées directement dans la demande.
- L’inventaire liste les Skills, MCP et sous-agents configurés. Le parcours AIEOS exécute les adaptateurs internes. L’activation de capacités Codex supplémentaires se fait depuis l’application native.

### Mémoire du projet

Ouvrez **Mémoire du projet** dans la barre latérale. Ajoutez une note que vous avez relue, indiquez sa source et choisissez son statut de preuve. Une affirmation utilisateur, une hypothèse et un résultat vérifié restent distincts. Le statut « Résultat vérifié » correspond à votre validation. La référence peut préciser la date de la source. Si une conversation du projet est ouverte, elle est liée à la note.

- **Rechercher** interroge SQLite FTS5 sans modèle. Laissez la recherche vide pour consulter les notes actives et les versions remplacées.
- **Remplacer** conserve la version précédente dans la liste et l’écarte de la recherche. **Supprimer** retire la version sélectionnée. Une suppression ne réactive pas une version antérieure.
- **Synthétiser avec Ollama** envoie explicitement la question et jusqu’à quatre souvenirs actifs au modèle local. Vérifiez la synthèse et ses références. Cette action reste indépendante de la conversation et de l’historique transmis aux moteurs.
- Les tours Ollama simples liés au projet et les questions sur les décisions précédentes peuvent aussi retrouver des notes automatiquement. Le journal indique les identifiants utilisés. Le volume injecté dépend de la place disponible après les sources et l’historique. Les réponses enrichies restent visibles dans l’historique, avec exclusion du contexte réutilisé automatiquement dans les autres tours.
- Pour transmettre délibérément un souvenir à Codex, copiez-le puis collez-le dans la demande. Relisez le texte et la source dans l’écran d’autorisation Codex. Les notes ne sont jamais recherchées automatiquement pour un tour cloud.

La mémoire est sauvegardée avec la base des conversations. FTS5 travaille sur les mots du texte. Les synonymes et traductions sans mot commun peuvent ne renvoyer aucun résultat. Le filtre refuse les secrets reconnaissables. Gardez les identifiants et autres informations confidentielles hors des notes. La suppression dans la base active ne retire pas les copies déjà sauvegardées.

### Passerelle MCP expérimentale

Le serveur stdio indépendant utilise le [SDK MCP Python](https://pypi.org/project/mcp/1.30.0/), épinglé dans `requirements-mcp.txt`. Installez-le dans une venv de test distincte si vous souhaitez expérimenter. Le parcours principal et le Coding Executor MXC conservent leurs paramètres actuels.

```powershell
.\.venv\Scripts\python.exe -m venv coding_jobs/aieos-mcp-sdk
.\coding_jobs\aieos-mcp-sdk\Scripts\python.exe -m pip install -r requirements-mcp.txt
.\coding_jobs\aieos-mcp-sdk\Scripts\python.exe -B benchmarks/mcp_gateway.py --codex
```

Le dernier test utilise deux projets et une base fictifs. Le client SDK appelle les outils et l’option `--codex` vérifie leur découverte par le binaire installé dans un profil temporaire, sans tour modèle. Pour un essai manuel séparé, pointez un client stdio isolé vers le Python de cette venv et `aieos_mcp.py --project NOM --root CHEMIN_CANONIQUE`. Le projet doit figurer dans le registre AIEOS. `search_code` ne renvoie que des extraits Git admissibles et bornés, accompagnés des lignes et de l’empreinte. Les souvenirs restent inaccessibles jusqu’à ce que l’opérateur ait relu les notes dans l’interface et autorisé leurs identifiants via `--allow-memory-id ID` au lancement. Le remplacement d’une note lui donne un nouvel identifiant à autoriser. Ces autorisations valent pour le client stdio qui démarre le processus. Le serveur n’expose que `search_code` et `recall`.

### Sauvegarde et restauration

1. Fermez AIEOS et attendez la fin des missions. Fermez aussi les commandes AIEOS en cours. La copie à froid évite de mélanger fichiers et transactions de deux instants.
2. Dans un dossier privé daté, copiez ensemble les bases `aieos_conversations.sqlite3`, `aieos_graph.sqlite3`, `aieos_feedback.sqlite3` si elle existe, leurs fichiers compagnons `-wal`, `-shm` et `-journal` encore présents, ainsi que `aieos_projects.json`, `mission_receipts`, `mission_plans` et les dossiers de missions à conserver sous `coding_jobs`. Les pièces jointes des conversations sont dans la base. Sauvegardez séparément les projets de travail et les sessions natives via leurs mécanismes habituels.
3. Pour restaurer, AIEOS fermé, mettez d’abord le jeu en place à l’abri. Copiez le jeu à restaurer depuis une seule sauvegarde, y compris les compagnons correspondants. Un ancien compagnon SQLite doit rester avec son ancienne base. Lancez `doctor`, puis vérifiez l’historique et une pièce jointe avant de reprendre une mission.

## Vérifier hors ligne

```powershell
.\.venv\Scripts\python.exe -m unittest -v test_aieos test_v02 test_aieos_models test_aieos_receipts aieos_graph aieos_local_agent aieos_mission aieos_codex aieos_coding aieos_planner aieos_dashboard aieos_web test_aieos_conversations test_aieos_memory test_aieos_v12
```

Les intégrations de test utilisent des fournisseurs simulés. Les outils CLI existants restent disponibles, dont `aieos.py doctor`, `aieos.py benchmark-warm` et `aieos.py quota`. La commande de quota seule interroge les métadonnées du compte Codex sans demander de tour de modèle.

## Validation réelle sur données fictives

```powershell
.\.venv\Scripts\python.exe -B benchmarks/agents.py --engine aieos --model auto --case conversation --case recherche --case exploration --case session_initiale --case reprise --case vision --case correction
.\.venv\Scripts\python.exe -B benchmarks/mxc_preflight.py --account
.\.venv\Scripts\python.exe -B benchmarks/pair_score.py --final --fixtures coding_jobs/pair-fixtures
.\.venv\Scripts\python.exe -B benchmarks/memory_score.py
.\.venv\Scripts\python.exe -B benchmarks/routing_v12.py
.\.venv\Scripts\python.exe -B benchmarks/compare_v12.py
.\.venv\Scripts\python.exe -B benchmarks/pair_score.py --pilot
```

Le prévol MXC teste les droits et les oracles de correction dans une copie temporaire. L’option `--account` lit seulement l’état d’authentification et les métadonnées de quota. Pour un futur tour Codex, reprendre ce prévol, vérifier les empreintes des deux fichiers de la fixture et soumettre le prompt annoncé après autorisation. Utiliser le Coding Executor en MXC strict avec `pricing.py` seul modifiable et `test_pricing.py` comme test indépendant. Laisser le repli de lecture élargie désactivé. Préserver reçu, diff, empreintes et identifiant de session. Examiner le candidat et ouvrir sa session native depuis l’identifiant observé.

Le manifeste final couvre 13 cas et génère les fichiers synthétiques, capture PNG comprise. Le pilote sélectionne quatre cas de ce corpus et réutilise les mêmes fixtures. Après autorisation distincte, utiliser le même modèle et effort Codex sur des copies identiques et plafonner chaque épreuve à un tour cloud par bras. Remplir le modèle JSON, puis utiliser `benchmarks/pair_score.py --pilot --compare aieos.json codex.json`. Pour la série complète avec mesures à froid et à chaud, utiliser `--final --compare`. Les quotas et tokens absents restent inconnus.

Les options `--bge-m3` des comparaisons mémoire et routage exigent la présence locale du modèle autorisé `bge-m3:latest`. Elles ne le téléchargent pas. `routing_v12.py --followups` mesure six relances fictives sur Nemotron local. `compare_v12.py --compare codex.json codex-mcp.json aieos.json` compare trois bras avec les mêmes tâches et oracles. Sa métrique principale inclut les tokens cloud observés des tentatives échouées au numérateur et les tâches validées au dénominateur. Les tokens en cache et les relevés de quota restent distincts.

Le [checkpoint technique](CHECKPOINT.md) documente l’état du projet et les preuves à reprendre lors de la revue.
