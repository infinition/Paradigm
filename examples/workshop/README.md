# Atelier Paradigm

Démonstration locale et interactive de réflexes de navigation appris. Le navigateur affiche les décisions du moteur Python, sans serveur externe ni dépendance JavaScript.

## Lancer

Depuis la racine du dépôt :

```sh
.venv/bin/python examples/workshop/serve.py
```

Ouvrir <http://127.0.0.1:8766>. Sur macOS, `Launch.command` lance le serveur et ouvre cette adresse. Pour un autre port, utiliser `--port 8767`.

Le serveur écoute uniquement sur l’interface locale. Les dépendances sont celles du projet : NumPy et scikit-learn. Sur une installation neuve, créer un environnement Python et installer le projet avec `pip install -e '.[dev]'`.

## Présentation en trois minutes

1. Démarrer sans entraînement : chaque déplacement sollicite le planificateur local.
2. Mettre en pause et cliquer sur **Apprendre les réflexes**. Les démonstrations sont produites et vérifiées dans d’autres scènes. L’apprentissage dure généralement quelques secondes sur le Mac de développement.
3. Rejouer la mission. Observer les décisions vertes, la couverture et la précision mesurées.
4. Créer une nouvelle configuration. Le modèle reste figé. Les positions absolues et identités des scènes ne font pas partie des entrées du modèle.
5. Déplacer un colis par glisser-déposer ou par deux clics. Choisir l’outil obstacle pour modifier le chemin. Un obstacle peut rendre la mission impossible : le système doit alors le signaler.
6. Augmenter la prudence pour comparer couverture et recours délibératifs. La vitesse ne change que l’animation.
7. Ouvrir **Comparer les contrôleurs**, puis exporter le JSON pour conserver résultats, configuration et journal.

Espace démarre ou suspend la mission. Flèche droite exécute une décision. L’interface est disponible en français et en anglais. Sur petit écran, les contrôles passent sous l’atelier.

## Protocole

- Politique : ExtraTreesClassifier, 48 arbres, profondeur maximale 19. Le substrat passe par `CompiledReflex` et `ParadigmRuntime`.
- Entrées : déplacement relatif vers la destination et obstacles dans un voisinage fixe. Aucun chemin optimal, identifiant de scène ou nom de colis n’est fourni au modèle.
- Enseignement : choix parmi les déplacements appartenant à un plus court chemin. Plusieurs actions peuvent être correctes.
- Entraînement : 20 à 320 scènes, graine 4101, 80 décisions par scène.
- Calibration : 45 scènes, graine 8202. Le seuil est choisi avec support minimal 60 et borne de Wilson indicative de 98 %.
- Certification distincte : 45 scènes, graine 8253. Le seuil est figé avant la mesure, support minimal 60 et borne indicative de 97 %.
- Les ensembles de configurations sont disjoints, vérification effectuée avant promotion.
- Comparaison : graine 9303, 24 scènes hors entraînement, trois destinations par scène. Les trois contrôleurs reçoivent les mêmes missions. Le modèle est figé pendant la comparaison.
- Une action illégale, une mémoire non certifiée ou une position revisitée provoque un recours au planificateur. L’audit du chemin optimal intervient après le choix et ne filtre pas les erreurs du réflexe.
- Les temps mesurés excluent animation, HTTP et audit. Le coût d’apprentissage est reporté séparément.

Les bornes de Wilson résument des décisions corrélées par scène : elles sont un critère expérimental, pas un certificat de sécurité statistique sur des missions indépendantes. Les jeux fixés sont désormais des suites de régression, pas des évaluations prospectives vierges. Aucune garantie de qualité hors distribution n’est revendiquée.

Les contrôles de validité et de reprise sont raccordés au runtime partagé. Le runtime refuse désormais un modèle marqué `selection_feasible=False`, même s’il émet une forte confiance. Les anciens modèles sans cette métadonnée conservent leur comportement.

## Périmètre des résultats

Le robot est une simulation cinématique discrète. Seule la navigation est apprise. La sélection des colis par couleur, la prise, le dépôt et l’enchaînement des destinations sont déterministes. Cette expérience ne démontre ni généralisation linguistique, ni perception, ni contact physique, ni apprentissage de la composition de compétences.

Un planificateur BFS sur cette petite grille est plus rapide que l’ensemble d’arbres. Réduire ses appels ne prouve donc pas un gain de latence. Un résultat LLM nécessite un benchmark avec un vrai fournisseur, ses vrais tokens et les mêmes missions. La comparaison locale ne fait aucun appel externe.

## Fournisseur LLM facultatif

L’icône des réglages accepte DeepSeek, Ollama ou un endpoint compatible avec `/chat/completions`. Les URL peuvent cibler le Mac, une machine distante ou un fournisseur. Les clés restent en mémoire du serveur et ne sont ni enregistrées sur disque, ni renvoyées au navigateur, ni incluses dans les exports.

Un appel transmet seulement la grille, la position, la destination et les actions légales. La réponse doit être un objet JSON contenant une action légale. Les réponses invalides et erreurs réseau entraînent une reprise locale, explicitement comptée. Les tokens proviennent de la réponse API, jamais d’une estimation. La sortie du modèle est une action, pas une preuve de correction.

Références des protocoles : [Ollama](https://docs.ollama.com/api/openai-compatibility), [DeepSeek](https://api-docs.deepseek.com/api/create-chat-completion/). Les noms de modèles sont modifiables ; leur disponibilité dépend de votre serveur ou compte.

## Vérification

```sh
.venv/bin/python -m pytest -q
```

`tests/test_workshop.py` vérifie le transfert de représentation relative, la séparation calibration/certification, le refus d’un réflexe non certifié, la reprise sur obstacle et boucle, l’absence de correction cachée par l’audit, les missions complètes et le contrat fournisseur avec transport simulé. Aucun appel payant n’est nécessaire pour les tests.
