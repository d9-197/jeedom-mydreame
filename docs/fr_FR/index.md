# Plugin MyDreame

Pilote les aspirateurs robots Dreame depuis Jeedom, via le cloud **Dreamehome**
(le compte de l'application Dreamehome). Testé avec un DreameBot D10s Plus
(`dreame.vacuum.r2240`) ; les autres modèles pris en charge par
[Tasshack/dreame-vacuum](https://github.com/Tasshack/dreame-vacuum) devraient
fonctionner, sans garantie.

Les comptes Mi Home (Xiaomi), Mova et Trouver ne sont pas gérés.

## Installation

1. Installez le plugin dans le dossier `plugins/mydreame` (le nom du dossier doit
   être l'identifiant du plugin).
2. Activez-le, puis lancez l'installation des dépendances. Python 3.11 ou plus
   récent est nécessaire (Debian 12).
3. Renseignez le compte (voir ci-dessous) : le démon démarre seul ensuite.

## Configuration

Dans la page de configuration du plugin (qui donne aussi les liens vers cette
documentation et le journal des modifications) :

- **E-mail** et **Mot de passe** du compte Dreamehome ;
- **Région** du compte (`eu` pour l'Europe) ;
- **Port du socket** du démon (55071 par défaut, à changer seulement en cas de conflit).

Le statut du compte s'affiche sous ces champs. Le mot de passe est transmis au
démon par son socket local, jamais en ligne de commande.

## Ajouter un robot

Sur la page du plugin, **Rechercher les robots** liste les appareils du compte.
**Créer** ajoute l'équipement ; ses commandes sont créées à l'enregistrement.

## Commandes

| Commande | Type | Rôle |
|---|---|---|
| État, Statut, Erreur | info | Libellés en français ; les codes bruts sont dans les commandes « Code … » (masquées) |
| Batterie, En charge, En ligne | info | |
| Durée du nettoyage, Surface nettoyée | info | Dernier nettoyage |
| Brosse principale, Brosse latérale, Filtre | info | Usure restante en %, et en heures |
| Carte | info | Image de la carte (voir plus bas) |
| Démarrer, Pause, Arrêter, Retour à la base, Localiser | action | |
| Régler la puissance, Régler le débit d’eau | action (liste) | |
| Nettoyer une pièce | action (liste) | Lance le nettoyage de la pièce choisie |
| Nettoyer des pièces | action (message) | Pour les scénarios : voir ci-dessous |
| Relire la carte | action | Redemande la carte et la liste des pièces |
| Rafraîchir | action | Relit toutes les valeurs |

Les valeurs arrivent en direct par MQTT et sont relues toutes les 10 minutes.

### Nettoyer plusieurs pièces depuis un scénario

Dans le champ message de **Nettoyer des pièces**, donnez les pièces séparées par
des virgules ou des points-virgules, par nom (sans tenir compte des majuscules)
ou par numéro : `Cuisine, Salon` ou `2;7`. La liste des pièces et leurs numéros
est visible dans la commande **Pièces** (masquée par défaut). Une pièce inconnue
arrête la commande avec une erreur.

La puissance et le débit d’eau utilisés sont les réglages en cours du robot.

## Carte

Le démon dessine une image à partir de la carte du robot : pièces colorées et
nommées, murs, zones interdites (rouge), zones sans serpillière (violet), murs
virtuels (trait rouge), base, robot et dernier trajet. Elle est relue au démarrage, sur
**Relire la carte** et quand le robot signale une nouvelle carte (au plus toutes
les 5 minutes). Pendant un nettoyage, l'image n'est pas mise à jour en continu.

### Nettoyer des pièces depuis la carte

Cliquez sur les pièces de la carte pour les sélectionner (un second clic retire
la pièce) : elles passent en bleu et leurs noms s'affichent sous la carte.
**Nettoyer la sélection** lance le nettoyage de ces pièces, dans l'ordre des clics,
avec la puissance et le débit d’eau en cours ; **Effacer** vide la sélection.

L'image est enregistrée dans le dossier temporaire du plugin, hors du site web, et
n'est servie qu'aux utilisateurs connectés à Jeedom.

## Disposition de la tuile

Au premier enregistrement, la tuile passe en disposition « tableau » : carte en
haut à gauche, état et commandes en haut à droite, dernier nettoyage en bas à
gauche, usure en bas à droite. Vous pouvez la modifier ensuite dans la
configuration avancée de l'équipement ; elle n'est pas réappliquée.

## Dépannage

- **Page Santé** : état du démon, du compte et dernière nouvelle de chaque robot.
- **Log `mydreame_daemon`** : connexion, MQTT, actions et lecture de la carte. Les
  identifiants des robots y sont masqués.
- **Erreur « Retirer la serpillière »** (code 68) : avertissement du robot, pas une
  panne.
- **Une action ne répond pas** : le cloud renvoie parfois « pas d'accusé de
  réception » alors que l'ordre est exécuté ; l'état réel arrive par MQTT.

## Licence et crédits

Plugin sous licence AGPL. La couche protocole (`resources/mydreamed/dreame/`)
et le format de carte viennent de Tasshack/dreame-vacuum, sous licence MIT.
