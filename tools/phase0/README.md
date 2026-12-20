# Phase 0 : test d'accès au cloud Dreamehome

Ce script vérifie, avant d'écrire le plugin, que l'on sait dialoguer avec un robot
Dreame via le compte Dreamehome. Il se lance sur ton ordinateur : le mot de passe
est tapé au clavier et ne quitte pas ta machine (hors connexion à Dreame).

Il réutilise la couche protocole de [Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum)
(licence MIT), téléchargée automatiquement à la version v2.0.5 dans `.cache/`.

## Prérequis

- Python 3.10 ou plus récent
- Un compte Dreamehome avec e-mail + mot de passe (pas une connexion Google/Apple)

## Lancement

```bash
cd tools/phase0
python3 -m venv .venv
. .venv/bin/activate            # Windows : .venv\Scripts\activate
pip install -r requirements.txt
python phase0.py --email ton@email.fr
```

Options :

| Option | Effet |
| --- | --- |
| `--region eu` | Région du compte (défaut `eu`, sinon `us`, `cn`, `ru`, `sg`…) |
| `--dock` | Envoie un retour à la base : le robot bouge |
| `--did <id>` | Choisit le robot si le compte en a plusieurs |
| `--mqtt-wait 60` | Durée d'écoute des événements temps réel, en secondes |
| `--debug` | Logs détaillés (attention : peuvent contenir des identifiants) |

Pendant l'écoute MQTT, change un réglage dans l'app Dreamehome (puissance
d'aspiration par exemple) pour déclencher un événement.

## Résultat

Le script affiche une ligne OK / ÉCHEC par étape et écrit `phase0_report.json`
(sans mot de passe ni jeton, identifiants de robot masqués). C'est ce fichier
qu'il faut renvoyer pour la suite.
