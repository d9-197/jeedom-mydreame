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

// Libellés français des noms d'énumération envoyés par le démon (noms Tasshack).
// Un nom absent d'une table est affiché tel quel, mis en forme (« REMOVE_MOP » -> « Remove mop »).
return array(
    'state' => array(
        'UNKNOWN' => 'Inconnu',
        'SWEEPING' => 'Aspiration',
        'IDLE' => 'Inactif',
        'PAUSED' => 'En pause',
        'ERROR' => 'Erreur',
        'RETURNING' => 'Retour à la base',
        'CHARGING' => 'En charge',
        'MOPPING' => 'Lavage',
        'DRYING' => 'Séchage',
        'WASHING' => 'Lavage des serpillières',
        'RETURNING_TO_WASH' => 'Retour pour lavage',
        'BUILDING' => 'Cartographie',
        'SWEEPING_AND_MOPPING' => 'Aspiration et lavage',
        'CHARGING_COMPLETED' => 'Charge terminée',
        'UPGRADING' => 'Mise à jour',
        'RETURNING_INSTALL_MOP' => 'Retour pour installer la serpillière',
        'RETURNING_REMOVE_MOP' => 'Retour pour retirer la serpillière',
        'AUTO_EMPTYING' => 'Vidage automatique',
        'REMOTE_CONTROL' => 'Télécommande',
        'SMART_CHARGING' => 'Charge intelligente',
        'SECOND_CLEANING' => 'Second passage',
        'SPOT_CLEANING' => 'Nettoyage localisé',
        'WAITING_FOR_TASK' => 'En attente de tâche',
    ),
    'status' => array(
        'UNKNOWN' => 'Inconnu',
        'IDLE' => 'Inactif',
        'PAUSED' => 'En pause',
        'CLEANING' => 'Nettoyage',
        'BACK_HOME' => 'Retour à la base',
        'PARTIAL_CLEANING' => 'Nettoyage partiel',
        'FOLLOW_WALL' => 'Suivi des murs',
        'CHARGING' => 'En charge',
        'OTA' => 'Mise à jour',
        'ERROR' => 'Erreur',
        'REMOTE_CONTROL' => 'Télécommande',
        'SLEEPING' => 'En veille',
        'STANDBY' => 'En attente',
        'SEGMENT_CLEANING' => 'Nettoyage de pièces',
        'ZONE_CLEANING' => 'Nettoyage de zone',
        'SPOT_CLEANING' => 'Nettoyage localisé',
        'FAST_MAPPING' => 'Cartographie rapide',
    ),
    'error' => array(
        'UNKNOWN' => 'Inconnue',
        'NO_ERROR' => 'Aucune',
        'DROP' => 'Roue suspendue',
        'CLIFF' => 'Capteur de vide',
        'BUMPER' => 'Pare-chocs bloqué',
        'BOX' => 'Bac à poussière absent',
        'WATERBOX_EMPTY' => 'Réservoir d\'eau vide',
        'BOX_FULL' => 'Bac à poussière plein',
        'BRUSH' => 'Brosse principale bloquée',
        'SIDE_BRUSH' => 'Brosse latérale bloquée',
        'FAN' => 'Ventilateur en défaut',
        'LEFT_WHEEL_MOTOR' => 'Roue gauche bloquée',
        'RIGHT_WHEEL_MOTOR' => 'Roue droite bloquée',
        'TURN_SUFFOCATE' => 'Robot coincé',
        'FORWARD_SUFFOCATE' => 'Robot coincé',
        'CHARGER_GET' => 'Base introuvable',
        'BATTERY_LOW' => 'Batterie faible',
        'CHARGE_FAULT' => 'Erreur de charge',
        'BLOCKED' => 'Robot bloqué',
        'LDS_ERROR' => 'Erreur du laser (LDS)',
        'LDS_BUMPER' => 'Capot du laser bloqué',
        'FILTER_BLOCKED' => 'Filtre bouché',
        'REMOVE_MOP' => 'Retirer la serpillière',
    ),
    'charging_status' => array(
        'UNKNOWN' => 'Inconnu',
        'CHARGING' => 'En charge',
        'NOT_CHARGING' => 'Pas en charge',
        'CHARGING_COMPLETED' => 'Charge terminée',
        'RETURN_TO_CHARGE' => 'Retour en charge',
    ),
    'suction_level' => array(
        'UNKNOWN' => 'Inconnu',
        'QUIET' => 'Silencieux',
        'STANDARD' => 'Standard',
        'STRONG' => 'Fort',
        'TURBO' => 'Turbo',
    ),
    // Types de pièce (SEGMENT_TYPE_CODE_TO_NAME de Tasshack), pour les pièces sans nom personnalisé
    'room_type' => array(
        0 => 'Pièce',
        1 => 'Salon',
        2 => 'Chambre principale',
        3 => 'Bureau',
        4 => 'Cuisine',
        5 => 'Salle à manger',
        6 => 'Salle de bain',
        7 => 'Balcon',
        8 => 'Couloir',
        9 => 'Buanderie',
        10 => 'Dressing',
        11 => 'Salle de réunion',
        12 => 'Bureau',
        13 => 'Salle de sport',
        14 => 'Salle de jeux',
        15 => 'Chambre',
    ),
    'water_volume' => array(
        'UNKNOWN' => 'Inconnu',
        'LOW' => 'Faible',
        'MEDIUM' => 'Moyen',
        'HIGH' => 'Élevé',
    ),
);
