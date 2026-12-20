<?php
/* This file is part of Jeedom.
 *
 * Jeedom is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * Jeedom is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with Jeedom. If not, see <http://www.gnu.org/licenses/>.
 */

/*
 * Image PNG de la carte d'un robot, pour le widget de la commande « Carte ».
 * Réservé aux utilisateurs connectés : l'image (plan du logement) est écrite par
 * le démon dans le dossier temporaire du plugin, hors de la racine web.
 * Appel : plugins/mydreame/core/php/mydreameMap.php?id=<id de l'équipement>[&format=json]
 * format=json : zones des pièces (écrites par le démon), noms des pièces et id de
 * la commande « Nettoyer des pièces », pour la sélection au clic dans le widget.
 */
require_once dirname(__FILE__) . '/../../../../core/php/core.inc.php';
include_file('core', 'authentification', 'php');

if (!isConnect()) {
    http_response_code(401);
    die();
}
$eqLogic = eqLogic::byId(intval(init('id')));
if (!is_object($eqLogic) || $eqLogic->getEqType_name() != 'mydreame') {
    http_response_code(404);
    die();
}
if (init('format') == 'json') {
    // Zones des pièces pour la sélection au clic, avec les noms et la commande à appeler
    $file = $eqLogic->getMapFile('json');
    $zones = $file === null ? null : json_decode(file_get_contents($file), true);
    if (!is_array($zones)) {
        http_response_code(404);
        die();
    }
    $names = array();
    foreach ($eqLogic->getConfiguration('rooms', array()) as $room) {
        $names[(string) $room['id']] = $room['name'];
    }
    $zones['rooms'] = (object) $names;
    // Commandes appelées par le widget (sélection de pièces, zones, point, édition)
    foreach (array('clean_rooms', 'clean_zones', 'go_to', 'map_edit') as $logicalId) {
        $cmd = $eqLogic->getCmd('action', $logicalId);
        $zones[$logicalId . '_id'] = is_object($cmd) ? $cmd->getId() : null;
    }
    header('Content-Type: application/json');
    header('Cache-Control: private, no-cache');
    echo json_encode($zones);
    die();
}
$file = $eqLogic->getMapFile();
if ($file === null) {
    http_response_code(404);
    die();
}
header('Content-Type: image/png');
header('Content-Length: ' . filesize($file));
header('Cache-Control: private, no-cache');
readfile($file);
