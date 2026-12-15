# AIEOS

AIEOS est un assistant d’ingénierie conversationnel pour Windows. Il conserve ses conversations, pièces jointes, événements et résultats sur le PC.

## Lancer AIEOS

Depuis PowerShell, démarrez Ollama si son service est arrêté. Les modèles Nemotron 3 Nano 4B et Qwen 3 4B doivent déjà être présents.

```powershell
$env:OLLAMA_NO_CLOUD = '1'
ollama serve
```

Dans un autre terminal ouvert à la racine du dépôt, démarrez l’interface.

```powershell
.\.venv\Scripts\python.exe aieos_web.py serve
```

Le serveur ouvre [AIEOS dans le navigateur](http://127.0.0.1:8765/). L’option `--no-browser` désactive cette ouverture. `Ctrl+C` arrête le serveur après la mission active. La lecture directe et le comptage CSV fonctionnent aussi sans Ollama.

## Parcours de travail

- Choisissez un projet dans la barre latérale. Le bouton `+` enregistre un dossier absolu dans le Project Registry existant.
- Écrivez une demande. **Auto** choisit Python pour une lecture exacte prise en charge, Ollama pour une analyse locale ou un candidat Codex pour une demande de modification accompagnée de fichiers et de tests explicites.
- Joignez des fichiers par le bouton ou par glisser-déposer. **Fichiers du projet** permet de choisir les sources. Une demande locale peut aussi nommer un chemin de projet relatif.
- **Manuel** permet de choisir Ollama, Codex en lecture ou le Coding Executor. Le catalogue découvert fournit les modèles et efforts disponibles. Renseignez l’estimation de quota et la réserve dans les paramètres avancés pour une mission Codex.
- L’écran d’autorisation Codex présente le périmètre de la demande, y compris les instructions globales Codex chargées. L’exécuteur vérifie ce périmètre et les fenêtres de quota avant l’inférence. Une mission bloquée par le quota reste en attente et peut être revérifiée sur demande.
- Le journal affiche les étapes et mesures effectivement reçues. Dès que Codex fournit un identifiant de session, **Ouvrir dans Codex** ouvre la session native. Une session de lecture terminée peut aussi être poursuivie depuis AIEOS, sur autorisation.
- Le mode développement travaille sur des copies de fichiers Python à la racine, lance les tests indépendants, vérifie les originaux et fournit le diff du candidat.

## Données et limites

- `aieos_conversations.sqlite3` contient les conversations, fichiers joints, résultats, autorisations et événements. Les checkpoints LangGraph restent dans `aieos_graph.sqlite3`. Les plans, rapports et copies Codex utilisent les dossiers existants. Ces données sont privées et stockées localement en clair.
- Les prompts originaux sont conservés jusqu’à 256 Kio par demande. AIEOS estime les tokens, fragmente les sources, compresse l’historique au besoin et journalise ces opérations. Les synthèses restent probabilistes. Les mesures affichées dépendent des champs renvoyés par le moteur. La fenêtre locale par défaut est de 4 096 tokens. `--local-context 8192` ou `16384` augmente le plafond sous réserve de la mémoire et des capacités du modèle.
- Les pièces jointes sont limitées à huit fichiers, 8 Mio par fichier et 20 Mio par demande. AIEOS lit les textes UTF-8, le code, CSV/TSV, XLSX et DOCX. Il inventorie les ZIP et lit leurs entrées texte sans extraire l’archive sur disque. Les PDF nécessitent un `pdftotext` fonctionnel et une couche de texte. Les fichiers XLS historiques et l’OCR ne sont pas pris en charge.
- Les images PNG et JPEG sont envoyées uniquement à un modèle dont le catalogue indique la capacité image. Codex demande une autorisation distincte pour la demande contenant les images.
- Les missions Codex présentent une estimation manuelle et une réserve, distinctes des mesures observées. Le mode développement utilise un profil Windows limité à la copie de travail et au runtime Python. Si le contrôle de lecture échoue, le développement s’arrête avant l’inférence. Avec le backend Windows `unelevated`, l’analyse en lecture passe par Codex App Server sans environnement d’exécution, avec les sources autorisées directement dans la demande.
- L’inventaire liste les Skills, MCP et sous-agents configurés. Le parcours AIEOS exécute les adaptateurs internes. L’activation de capacités Codex supplémentaires se fait depuis l’application native.

## Vérifier hors ligne

```powershell
.\.venv\Scripts\python.exe -m unittest -v test_aieos test_v02 test_aieos_models test_aieos_receipts aieos_graph aieos_local_agent aieos_mission aieos_codex aieos_coding aieos_planner aieos_dashboard aieos_web test_aieos_conversations
```

Les intégrations de test utilisent des fournisseurs simulés. Les outils CLI existants restent disponibles, dont `aieos.py doctor`, `aieos.py benchmark-warm` et `aieos.py quota`. La commande de quota seule interroge les métadonnées du compte Codex sans demander de tour de modèle.

Le [checkpoint technique](CHECKPOINT.md) documente l’état du projet et les preuves à reprendre lors de la revue.
