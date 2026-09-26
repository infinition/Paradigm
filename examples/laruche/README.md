# LaRuche avec Paradigm

Sur macOS, lancer `Launch.command` dans ce dossier. Il ouvre le binaire LaRuche compilé avec le pont actif et démarre le service Paradigm sur `127.0.0.1:8765` si nécessaire. Le modèle et la clé restent ceux configurés dans LaRuche.

Le lanceur utilise `../laruche/laruche/target/debug/laruche`. Définir `LARUCHE_BIN` pour utiliser un autre binaire contenant le pont. Compilation : `cargo build -p laruche-bureau --offline` depuis le workspace Rust de LaRuche. Fermer une ancienne instance avant le lancement conjoint pour que la nouvelle instance hérite de `LARUCHE_PARADIGM_URL`.

La mémoire persiste dans `checkpoints/laruche-live/engine.pkl`, ignoré par Git. Ce fichier utilise pickle et doit rester un artefact local de confiance. Le service reste local. Un service déjà présent est réutilisé avec sa configuration existante.

Le profil du lanceur utilise la certification par famille, le contrat d’équivalence des tests et 5 % d’échantillonnage délibératif sur les décisions éligibles. L’échantillonnage conserve des observations fraîches après activation des réflexes. Il ne garantit pas qu’une famille rare accumulera assez de preuves ; les seuils existants ne sont pas abaissés.

## Ce qui fonctionne

- Acquisition depuis des décisions délibératives vérifiées dans des missions réussies.
- Réflexes pour les outils autorisés et leurs arguments validés.
- Chemins de lecture relatifs au workspace, matérialisés dans le workspace courant. Le rôle du fichier doit rester le même ; il ne s’agit pas d’une synthèse de chemin libre.
- Normalisation du nom du workspace dans l’objectif, sans supprimer les autres mots de l’instruction.
- Isolation des épisodes de sessions concurrentes, partage du compilateur et des familles.
- Repli si le modèle, la famille, la disponibilité, le risque ou les arguments ne permettent pas l’exécution.
- Repli si un réflexe veut répéter immédiatement son dernier appel.
- Rechargement des modèles d’arguments et des compteurs après redémarrage.

## Observer

- `GET /v1/telemetry` : familles, couverture implicite via les compteurs, motifs de repli, nombre d’appels évités, utilisation réelle du fournisseur.
- `GET /v1/manifest` : autorisations par famille.
- `GET /v1/log?last=50` : provenance et motifs des décisions récentes.

`provider_usage` est alimenté par le binaire LaRuche mis à jour. Il compte les réponses du modèle au niveau du fournisseur, une fois par réponse, même sans outil. Les anciens compteurs `llm_tokens_spent` restent issus des observations d’outils pour compatibilité. Ne pas additionner les deux sources. Les champs `*_avoided_estimate` sont des estimations, pas des économies mesurées face à un témoin.

## Test rapide sans facturation

```sh
.venv/bin/python -m pytest -q tests/test_integration.py
```

Le test de transfert entraîne la procédure sur plusieurs répertoires, sauvegarde et recharge le moteur, puis vérifie le déclenchement dans un répertoire inédit avec les bons arguments. Le professeur y est une fixture contrôlée : ce test démontre le contrat d’intégration, pas un gain de tokens sur DeepSeek.

## Limites à garder visibles

Les missions inhabituelles doivent encore passer par le modèle. La généralisation des formulations naturelles reste un problème de recherche. Ce changement ne rend pas autonomes les écritures de code et ne désactive aucune protection. Aucun gain réel sur DeepSeek n’a été mesuré dans cette livraison, et aucun modèle Ollama n’était joignable sur le Mac lors de la vérification.

Jev motive la séparation entre décision typée et génération de texte. L’article [Inside Jev](https://medium.com/@bijit211987/inside-jev-architecture-of-a-decision-model-a7b0fc659b74) présente une reconstruction hypothétique, pas une spécification publique de son architecture. Paradigm ne prétend ni reproduire son entraînement ni hériter de ses résultats.
