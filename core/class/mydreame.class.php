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

require_once __DIR__ . '/../../../../core/php/core.inc.php';

class mydreame extends eqLogic {

    const DEFAULT_SOCKET_PORT = 55071;
    const DAEMON_DIR = __DIR__ . '/../../resources/mydreamed';
    const DAEMON_SCRIPT = 'mydreamed.py';

    /*     * ************************* Démon ****************************** */

    public static function deamon_info() {
        $return = array();
        $return['log'] = __CLASS__;
        $return['state'] = 'nok';
        $pid_file = jeedom::getTmpFolder(__CLASS__) . '/daemon.pid';
        if (file_exists($pid_file)) {
            if (@posix_getsid(trim(file_get_contents($pid_file)))) {
                $return['state'] = 'ok';
            } else {
                shell_exec(system::getCmdSudo() . 'rm -rf ' . $pid_file . ' 2>&1 > /dev/null');
            }
        }
        $return['launchable'] = 'ok';
        if (count(self::getAccounts()) == 0) {
            $return['launchable'] = 'nok';
            $return['launchable_message'] = __('Renseignez l\'e-mail et le mot de passe du compte Dreamehome', __FILE__);
        }
        return $return;
    }

    private static function getPython3() {
        if (method_exists('system', 'getCmdPython3')) {
            return system::getCmdPython3(__CLASS__);
        }
        return 'python3 ';
    }

    /**
     * Lignes du plugin dans la page Santé de Jeedom.
     */
    public static function health() {
        $return = array();
        $deamon = self::deamon_info();
        $return[] = array(
            'test' => __('Démon', __FILE__),
            'result' => $deamon['state'] == 'ok' ? __('Démarré', __FILE__) : __('Arrêté', __FILE__),
            'advice' => $deamon['state'] == 'ok' ? '' : __('Démarrez le démon depuis la page du plugin', __FILE__),
            'state' => $deamon['state'] == 'ok',
        );
        $statuses = config::byKey('account_statuses', __CLASS__, array());
        if (!is_array($statuses)) {
            $statuses = json_decode((string) $statuses, true) ?: array();
        }
        $advices = array(
            'auth_failed' => __('Vérifiez e-mail, mot de passe et région dans la configuration', __FILE__),
            'missing_credentials' => __('Renseignez le compte Dreamehome dans la configuration', __FILE__),
            'error' => __('Consultez le log mydreame_daemon', __FILE__),
            'not_connected' => __('Redémarrez le démon', __FILE__),
        );
        foreach (self::getAccounts() as $index => $account) {
            $status = isset($statuses[(string) $index]) ? $statuses[(string) $index]
                : ($index == 0 ? config::byKey('account_status', __CLASS__, 'stopped') : 'not_connected');
            $return[] = array(
                'test' => __('Compte Dreamehome', __FILE__) . ' ' . ($index + 1) . ' (' . self::redact($account['email']) . ')',
                'result' => $status,
                'advice' => isset($advices[$status]) ? $advices[$status] : '',
                'state' => $status == 'connected',
            );
        }
        foreach (self::byType(__CLASS__, true) as $eqLogic) {
            $online = $eqLogic->getCmd('info', 'online');
            $value = is_object($online) ? $online->execCmd() : null;
            $date = is_object($online) ? $online->getCollectDate() : '';
            // Les propriétés sont relues toutes les 10 minutes : au-delà de 30, le suivi est arrêté.
            $recent = $date != '' && (time() - strtotime($date)) < 1800;
            $return[] = array(
                'test' => $eqLogic->getHumanName(),
                'result' => ($value ? __('En ligne', __FILE__) : __('Hors ligne', __FILE__))
                    . ($date != '' ? ' (' . $date . ')' : ''),
                'advice' => $recent ? '' : __('Aucune nouvelle du robot depuis plus de 30 minutes', __FILE__),
                'state' => $value && $recent,
            );
        }
        return $return;
    }

    public static function getSocketPort() {
        return intval(config::byKey('socketport', __CLASS__, self::DEFAULT_SOCKET_PORT));
    }

    public static function deamon_start() {
        self::deamon_stop();
        $deamon_info = self::deamon_info();
        if ($deamon_info['launchable'] != 'ok') {
            throw new Exception(__('Veuillez vérifier la configuration', __FILE__));
        }
        config::save('account_status', 'starting', __CLASS__);

        $path = realpath(self::DAEMON_DIR);
        $cmd = self::getPython3() . $path . '/' . self::DAEMON_SCRIPT;
        $cmd .= ' --loglevel ' . log::convertLogLevel(log::getLogLevel(__CLASS__));
        $cmd .= ' --socketport ' . self::getSocketPort();
        $cmd .= ' --callback ' . network::getNetworkAccess('internal', 'proto:127.0.0.1:port:comp') . '/plugins/mydreame/core/php/jeeMydreame.php';
        $cmd .= ' --apikey ' . jeedom::getApiKey(__CLASS__);
        $cmd .= ' --pid ' . jeedom::getTmpFolder(__CLASS__) . '/daemon.pid';
        // Les identifiants ne passent pas en ligne de commande (visibles avec ps) :
        // ils sont envoyés par le socket une fois le démon démarré.
        log::add(__CLASS__, 'info', 'Lancement du démon : ' . $cmd);
        exec($cmd . ' >> ' . log::getPathToLog(__CLASS__ . '_daemon') . ' 2>&1 &');

        $i = 0;
        while ($i < 10) {
            $deamon_info = self::deamon_info();
            if ($deamon_info['state'] == 'ok') {
                break;
            }
            sleep(1);
            $i++;
        }
        if ($i >= 10) {
            log::add(__CLASS__, 'error', __('Impossible de lancer le démon, consultez le log mydreame_daemon', __FILE__), 'unableStartDeamon');
            return false;
        }
        message::removeAll(__CLASS__, 'unableStartDeamon');

        // Le socket s'ouvre peu après le fichier pid : quelques essais avant d'abandonner.
        for ($try = 0; $try < 5; $try++) {
            if (self::sendLogin()) {
                break;
            }
            sleep(1);
        }
        return true;
    }

    public static function deamon_stop() {
        $pid_file = jeedom::getTmpFolder(__CLASS__) . '/daemon.pid';
        if (file_exists($pid_file)) {
            $pid = intval(trim(file_get_contents($pid_file)));
            system::kill($pid);
        }
        sleep(1);
        system::kill(self::DAEMON_SCRIPT);
        sleep(1);
        config::save('account_status', 'stopped', __CLASS__);
    }

    /**
     * Envoie un message JSON au démon. Retourne false si le socket est injoignable.
     */
    public static function sendToDaemon(array $params) {
        $params['apikey'] = jeedom::getApiKey(__CLASS__);
        $payload = json_encode($params);
        $socket = @socket_create(AF_INET, SOCK_STREAM, SOL_TCP);
        if ($socket === false) {
            return false;
        }
        if (!@socket_connect($socket, '127.0.0.1', self::getSocketPort())) {
            socket_close($socket);
            return false;
        }
        socket_write($socket, $payload, strlen($payload));
        socket_close($socket);
        return true;
    }

    const MAX_ACCOUNTS = 3;

    /**
     * Suffixe des clés de configuration du compte n (0, 1, 2) : '' puis '2', '3'.
     */
    public static function accountSuffix($index) {
        return $index == 0 ? '' : (string) ($index + 1);
    }

    /**
     * Comptes renseignés : array(index => array(email, password, region)).
     */
    public static function getAccounts() {
        $accounts = array();
        for ($i = 0; $i < self::MAX_ACCOUNTS; $i++) {
            $suffix = self::accountSuffix($i);
            $email = trim((string) config::byKey('email' . $suffix, __CLASS__));
            $password = (string) config::byKey('password' . $suffix, __CLASS__);
            if ($email != '' && $password != '') {
                $accounts[$i] = array('email' => $email, 'password' => $password,
                    'region' => config::byKey('region' . $suffix, __CLASS__, 'eu'));
            }
        }
        return $accounts;
    }

    public static function sendLogin() {
        $accounts = self::getAccounts();
        log::add(__CLASS__, 'debug', 'Envoi de ' . count($accounts) . ' compte(s) au démon');
        $list = array();
        for ($i = 0; $i < self::MAX_ACCOUNTS; $i++) {
            // Les comptes vides sont envoyés vides pour garder leur numéro
            $list[] = isset($accounts[$i]) ? $accounts[$i] : array('email' => '', 'password' => '', 'region' => 'eu');
        }
        return self::sendToDaemon(array(
            'action' => 'login',
            'accounts' => $list,
            // Dossier où le démon écrit les images des cartes (lues par core/php/mydreameMap.php)
            'map_dir' => self::getMapDir(),
        ));
    }

    public static function getMapDir() {
        return jeedom::getTmpFolder(__CLASS__) . '/maps';
    }

    /**
     * Chemin de l'image de la carte (png) ou des zones des pièces (json) écrites par le démon, ou null.
     */
    public function getMapFile($extension = 'png') {
        $did = (string) $this->getLogicalId();
        if (!preg_match('/^[A-Za-z0-9._-]+$/', $did) || !in_array($extension, array('png', 'json'))) {
            return null;
        }
        $file = self::getMapDir() . '/map_' . $did . '.' . $extension;
        return file_exists($file) ? $file : null;
    }

    /**
     * Messages reçus du démon (voir core/php/jeeMydreame.php).
     */
    public static function handleDaemonMessage(array $message) {
        if (isset($message['devices']) && is_array($message['devices'])) {
            foreach ($message['devices'] as $did => $values) {
                $eqLogic = self::byLogicalId((string) $did, __CLASS__);
                if (is_object($eqLogic) && $eqLogic->getIsEnable() && is_array($values)) {
                    $eqLogic->applyDaemonValues($values);
                }
            }
        }
        if (isset($message['account'])) {
            $account = $message['account'];
            $status = isset($account['status']) ? $account['status'] : 'unknown';
            config::save('account_status', $status, __CLASS__);
            if (isset($account['statuses']) && is_array($account['statuses'])) {
                config::save('account_statuses', json_encode($account['statuses']), __CLASS__);
            }
            if (isset($account['devices']) && is_array($account['devices'])) {
                config::save('account_devices', json_encode($account['devices']), __CLASS__);
                config::save('account_devices_time', time(), __CLASS__);
            }
            log::add(__CLASS__, 'info', 'Compte Dreamehome : ' . $status
                . (isset($account['devices']) ? ', ' . count($account['devices']) . ' appareil(s)' : ''));
            $statuses = isset($account['statuses']) && is_array($account['statuses']) ? $account['statuses'] : array();
            if ($status == 'auth_failed' || in_array('auth_failed', $statuses)) {
                message::add(__CLASS__, __('Connexion au compte Dreamehome refusée : vérifiez e-mail, mot de passe et région', __FILE__), '', 'authFailed');
            } else {
                message::removeAll(__CLASS__, 'authFailed');
            }
        }
    }

    /*     * ************************* États ****************************** */

    // Propriétés à libellé : le démon envoie <clé> (code) et <clé>_name (nom Tasshack).
    const ENUM_KEYS = array('state', 'status', 'error', 'charging_status', 'suction_level', 'water_volume');
    const VALUE_KEYS = array('online', 'battery', 'cleaning_time', 'cleaned_area', 'main_brush_left', 'side_brush_left', 'filter_left',
        'main_brush_time_left', 'side_brush_time_left', 'filter_time_left', 'sensor_dirty_left',
        'volume', 'child_lock', 'dnd', 'dnd_start', 'dnd_end', 'current_map');

    private static $labels = null;

    /**
     * Libellé français d'un nom d'énumération ; à défaut, le nom mis en forme.
     */
    public static function label($group, $name) {
        if (self::$labels === null) {
            self::$labels = include __DIR__ . '/../config/labels.php';
        }
        if (isset(self::$labels[$group][$name])) {
            return self::$labels[$group][$name];
        }
        return ucfirst(strtolower(str_replace('_', ' ', (string) $name)));
    }

    public function applyDaemonValues(array $values) {
        foreach ($values as $key => $value) {
            if ($key == 'rooms' && is_array($value)) {
                $this->updateRooms($value);
            } elseif ($key == 'maps' && is_array($value)) {
                $this->updateMaps($value);
            } elseif ($key == 'map_time') {
                // L'image est déjà écrite ; la valeur (horodatage) sert à recharger le widget.
                $this->checkAndUpdateCmd('map', intval($value));
            } elseif (in_array($key, self::VALUE_KEYS)) {
                $this->checkAndUpdateCmd($key, $value);
            } elseif (in_array($key, self::ENUM_KEYS)) {
                $this->checkAndUpdateCmd($key . '_code', $value);
                if ($key == 'charging_status') {
                    // 1 = en charge (DreameVacuumChargingStatus.CHARGING)
                    $this->checkAndUpdateCmd('charging', intval($value) == 1 ? 1 : 0);
                }
            } elseif (substr($key, -5) == '_name' && in_array(substr($key, 0, -5), self::ENUM_KEYS)) {
                $group = substr($key, 0, -5);
                $this->checkAndUpdateCmd($group, self::label($group, $value));
            }
        }
    }

    /*     * ************************* Pièces ****************************** */

    /**
     * Nom affiché d'une pièce : nom donné dans l'app, sinon son type (« Chambre 2 »).
     */
    public static function roomName(array $room) {
        if (isset($room['name']) && trim((string) $room['name']) !== '') {
            return trim((string) $room['name']);
        }
        $type = isset($room['type']) ? intval($room['type']) : 0;
        if ($type == 0) {
            return 'Pièce ' . intval($room['id']);
        }
        $name = self::label('room_type', $type);
        $index = isset($room['index']) ? intval($room['index']) : 0;
        return $index > 0 ? $name . ' ' . ($index + 1) : $name;
    }

    public function updateRooms(array $rooms) {
        $list = array();
        $listValue = array();
        foreach ($rooms as $room) {
            if (!isset($room['id'])) {
                continue;
            }
            $name = self::roomName($room);
            $list[] = array('id' => intval($room['id']), 'name' => $name);
            $listValue[] = intval($room['id']) . '|' . str_replace(array('|', ';'), ' ', $name);
        }
        $this->setConfiguration('rooms', $list);
        $this->save(true);
        $cmd = $this->getCmd('action', 'clean_room');
        if (is_object($cmd)) {
            $cmd->setConfiguration('listValue', implode(';', $listValue));
            $cmd->save();
        }
        $this->checkAndUpdateCmd('rooms', implode(', ', array_map(function ($r) {
            return $r['name'] . ' (' . $r['id'] . ')';
        }, $list)));
        log::add(__CLASS__, 'info', $this->getHumanName() . ' : ' . count($list) . ' pièce(s)');
    }

    /**
     * Cartes enregistrées (étages) : liste de « Changer de carte » et info « Cartes ».
     */
    public function updateMaps(array $maps) {
        $listValue = array();
        $names = array();
        foreach ($maps as $map) {
            if (!isset($map['id'])) {
                continue;
            }
            $name = trim((string) (isset($map['name']) ? $map['name'] : ''));
            if ($name === '') {
                $name = 'Carte ' . intval($map['id']);
            }
            $listValue[] = intval($map['id']) . '|' . str_replace(array('|', ';'), ' ', $name);
            $names[] = $name . ' (' . intval($map['id']) . ')';
        }
        $cmd = $this->getCmd('action', 'select_map');
        if (is_object($cmd)) {
            $cmd->setConfiguration('listValue', implode(';', $listValue));
            $cmd->save();
        }
        $this->checkAndUpdateCmd('maps', implode(', ', $names));
    }

    /**
     * Identifiants de pièce à partir d'un texte « Salon, Cuisine » ou « 1, 3 ».
     */
    public function resolveRooms($text) {
        $rooms = $this->getConfiguration('rooms', array());
        $ids = array();
        foreach (preg_split('/[,;]/', (string) $text) as $part) {
            $part = trim($part);
            if ($part === '') {
                continue;
            }
            $found = null;
            foreach ($rooms as $room) {
                if (ctype_digit($part) && intval($part) == $room['id']) {
                    $found = $room['id'];
                } elseif (mb_strtolower($part) == mb_strtolower($room['name'])) {
                    $found = $room['id'];
                }
            }
            if ($found === null) {
                throw new Exception(__('Pièce inconnue', __FILE__) . ' : ' . $part);
            }
            $ids[] = $found;
        }
        return $ids;
    }

    /*     * ************************* Équipement *************************** */

    public function postSave() {
        $definitions = json_decode(file_get_contents(__DIR__ . '/../config/commands.json'), true);
        if (!is_array($definitions)) {
            log::add(__CLASS__, 'error', 'core/config/commands.json illisible');
            return;
        }
        $order = 0;
        foreach ($definitions as $def) {
            $cmd = $this->getCmd(null, $def['logicalId']);
            if (is_object($cmd)) {
                // Jeedom retire l'apostrophe droite des noms (cleanComponanteName) :
                // les commandes créées avant le passage à « ’ » sont renommées.
                if (strpos($def['name'], '’') !== false && $cmd->getName() == str_replace('’', '', $def['name'])) {
                    $cmd->setName($def['name']);
                    $cmd->save();
                }
                continue;
            }
            $cmd = new mydreameCmd();
            $cmd->setEqLogic_id($this->getId());
            $cmd->setLogicalId($def['logicalId']);
            $cmd->setName(__($def['name'], __FILE__));
            $cmd->setType($def['type']);
            $cmd->setSubType($def['subType']);
            $cmd->setIsVisible(isset($def['isVisible']) ? $def['isVisible'] : 1);
            $cmd->setIsHistorized(isset($def['isHistorized']) ? $def['isHistorized'] : 0);
            if (isset($def['unite'])) {
                $cmd->setUnite($def['unite']);
            }
            if (isset($def['template'])) {
                $cmd->setTemplate('dashboard', $def['template']);
                $cmd->setTemplate('mobile', $def['template']);
            }
            if (isset($def['generic_type'])) {
                $cmd->setGeneric_type($def['generic_type']);
            }
            if (isset($def['minValue'])) {
                $cmd->setConfiguration('minValue', $def['minValue']);
            }
            if (isset($def['maxValue'])) {
                $cmd->setConfiguration('maxValue', $def['maxValue']);
            }
            foreach (array('siid', 'piid', 'aiid', 'listValue') as $key) {
                if (isset($def[$key])) {
                    $cmd->setConfiguration($key, $def[$key]);
                }
            }
            if (array_key_exists('setValue', $def)) {
                // Valeur fixe envoyée par la commande (JSON : true, false, nombre)
                $cmd->setConfiguration('setValue', json_encode($def['setValue']));
            }
            if (isset($def['value'])) {
                $info = $this->getCmd('info', $def['value']);
                if (is_object($info)) {
                    $cmd->setValue($info->getId());
                }
            }
            $cmd->setOrder($order++);
            $cmd->save();
        }
        if (intval($this->getConfiguration('layoutVersion', 0)) < self::LAYOUT_VERSION) {
            $this->applyDefaultLayout();
            $this->setConfiguration('layoutVersion', self::LAYOUT_VERSION);
            $this->save(true); // sans repasser par postSave
        }
    }

    /*     * ************************* Disposition de la tuile *************** */

    const LAYOUT_VERSION = 2;

    // Tableau 3 x 2 : carte | état et commandes ; dernier nettoyage | usure et remises
    // à zéro ; volume et verrouillage | ne pas déranger.
    // Valeur : array(ligne, colonne, retour à la ligne après la commande).
    const LAYOUT = array(
        'map' => array(1, 1, 0),
        'state' => array(1, 2, 0),
        'status' => array(1, 2, 0),
        'error' => array(1, 2, 1),
        'battery' => array(1, 2, 0),
        'charging' => array(1, 2, 0),
        'online' => array(1, 2, 1),
        'start' => array(1, 2, 0),
        'pause' => array(1, 2, 0),
        'stop' => array(1, 2, 0),
        'dock' => array(1, 2, 0),
        'locate' => array(1, 2, 0),
        'refresh_map' => array(1, 2, 1),
        'clean_room' => array(1, 2, 1),
        'set_suction_level' => array(1, 2, 1),
        'set_water_volume' => array(1, 2, 1),
        'select_map' => array(1, 2, 1),
        'cleaning_time' => array(2, 1, 0),
        'cleaned_area' => array(2, 1, 0),
        'main_brush_left' => array(2, 2, 0),
        'main_brush_time_left' => array(2, 2, 0),
        'reset_main_brush' => array(2, 2, 1),
        'side_brush_left' => array(2, 2, 0),
        'side_brush_time_left' => array(2, 2, 0),
        'reset_side_brush' => array(2, 2, 1),
        'filter_left' => array(2, 2, 0),
        'filter_time_left' => array(2, 2, 0),
        'reset_filter' => array(2, 2, 1),
        'sensor_dirty_left' => array(2, 2, 0),
        'reset_sensor' => array(2, 2, 1),
        'set_volume' => array(3, 1, 1),
        'child_lock' => array(3, 1, 0),
        'child_lock_on' => array(3, 1, 0),
        'child_lock_off' => array(3, 1, 1),
        'dnd' => array(3, 2, 0),
        'dnd_on' => array(3, 2, 0),
        'dnd_off' => array(3, 2, 1),
        'dnd_start' => array(3, 2, 0),
        'dnd_end' => array(3, 2, 1),
    );
    // Masquées : la valeur est déjà affichée ailleurs, la commande fait doublon, ou elle
    // sert au widget de la carte et aux scénarios (messages).
    const LAYOUT_HIDDEN = array('suction_level', 'water_volume', 'rooms', 'refresh_rooms', 'volume',
        'maps', 'current_map', 'clean_zones', 'go_to', 'map_edit', 'set_dnd_start', 'set_dnd_end');

    /**
     * Disposition « tableau » de Jeedom, appliquée une fois par version de LAYOUT_VERSION.
     * L'utilisateur peut ensuite la modifier dans la configuration avancée de l'équipement.
     */
    public function applyDefaultLayout() {
        $this->setDisplay('layout::dashboard', 'table');
        $this->setDisplay('layout::dashboard::table::nbLine', 3);
        $this->setDisplay('layout::dashboard::table::nbColumn', 2);
        $this->setDisplay('layout::dashboard::table::parameters', array(
            'center' => 1,
            'styletd' => 'padding:3px;',
            'style::td::1::1' => 'vertical-align:top;',
            'style::td::1::2' => 'vertical-align:middle;',
        ));
        $order = 0;
        foreach (self::LAYOUT as $logicalId => $place) {
            $cmd = $this->getCmd(null, $logicalId);
            if (!is_object($cmd)) {
                continue;
            }
            $this->setDisplay('layout::dashboard::table::cmd::' . $cmd->getId() . '::line', $place[0]);
            $this->setDisplay('layout::dashboard::table::cmd::' . $cmd->getId() . '::column', $place[1]);
            $cmd->setDisplay('forceReturnLineAfter', $place[2]);
            $cmd->setIsVisible(1);
            $cmd->setOrder($order++);
            $cmd->save();
        }
        foreach ($this->getCmd() as $cmd) {
            if (isset(self::LAYOUT[$cmd->getLogicalId()])) {
                continue;
            }
            $this->setDisplay('layout::dashboard::table::cmd::' . $cmd->getId() . '::line', 3);
            $this->setDisplay('layout::dashboard::table::cmd::' . $cmd->getId() . '::column', 2);
            if (in_array($cmd->getLogicalId(), self::LAYOUT_HIDDEN)) {
                $cmd->setIsVisible(0);
            }
            $cmd->setOrder($order++);
            $cmd->save();
        }
    }

    /*     * ************************* Recherche des robots ****************** */

    /**
     * Liste brute des appareils enregistrée par handleDaemonMessage.
     * config::byKey() décode déjà le JSON enregistré : on accepte donc un tableau
     * ou une chaîne.
     */
    public static function getStoredDevices() {
        $devices = config::byKey('account_devices', __CLASS__, array());
        if (is_string($devices)) {
            $devices = json_decode($devices, true);
        }
        return is_array($devices) ? $devices : array();
    }

    /**
     * Appareils du compte, tels que le démon les a envoyés, avec l'équipement
     * Jeedom correspondant s'il existe déjà.
     */
    public static function getAccountDevices() {
        $devices = self::getStoredDevices();
        $result = array();
        foreach ($devices as $device) {
            if (!isset($device['did']) || $device['did'] === '') {
                continue;
            }
            $device['isVacuum'] = (strpos((string) $device['model'], '.vacuum.') !== false);
            $eqLogic = eqLogic::byLogicalId((string) $device['did'], __CLASS__);
            $device['eqLogic_id'] = is_object($eqLogic) ? $eqLogic->getId() : null;
            $device['eqLogic_name'] = is_object($eqLogic) ? $eqLogic->getHumanName() : null;
            $result[] = $device;
        }
        return $result;
    }

    /**
     * Demande au démon la liste à jour et attend sa réponse (8 s au plus).
     */
    public static function refreshAccountDevices() {
        $before = intval(config::byKey('account_devices_time', __CLASS__, 0));
        if (!self::sendToDaemon(array('action' => 'list_devices'))) {
            throw new Exception(__('Le démon ne répond pas : démarrez-le depuis la page de configuration du plugin', __FILE__));
        }
        for ($i = 0; $i < 16; $i++) {
            usleep(500000);
            if (intval(config::byKey('account_devices_time', __CLASS__, 0)) > $before) {
                break;
            }
        }
        return self::getAccountDevices();
    }

    /**
     * Crée l'équipement d'un robot du compte (ou renvoie celui qui existe).
     */
    public static function createFromDevice($did) {
        $did = (string) $did;
        foreach (self::getAccountDevices() as $device) {
            if ((string) $device['did'] !== $did) {
                continue;
            }
            $eqLogic = self::byLogicalId($did, __CLASS__);
            if (is_object($eqLogic)) {
                return $eqLogic;
            }
            $eqLogic = new self();
            $eqLogic->setEqType_name(__CLASS__);
            $eqLogic->setLogicalId($did);
            $name = trim((string) $device['name']) != '' ? $device['name'] : $device['model'];
            $eqLogic->setName($name);
            $eqLogic->setConfiguration('model', $device['model']);
            $eqLogic->setIsEnable(1);
            $eqLogic->setIsVisible(1);
            $eqLogic->save();
            log::add(__CLASS__, 'info', 'Équipement créé : ' . $name . ' (' . $device['model'] . ')');
            return $eqLogic;
        }
        throw new Exception(__('Appareil introuvable sur le compte, relancez la recherche', __FILE__));
    }

    public static function redact($text) {
        $text = (string) $text;
        return preg_replace('/(?<=.{3})[^@](?=[^@]*@)/', '*', $text);
    }

    /*     * ************************* Configuration ************************ */

    public static function postConfig_email($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_password($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_region($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_email2($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_password2($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_region2($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_email3($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_password3($value) {
        self::resendLoginIfRunning();
    }

    public static function postConfig_region3($value) {
        self::resendLoginIfRunning();
    }

    private static function resendLoginIfRunning() {
        $info = self::deamon_info();
        if ($info['state'] == 'ok' && $info['launchable'] == 'ok') {
            self::sendLogin();
        }
    }
}

class mydreameCmd extends cmd {

    public function dontRemoveCmd() {
        return true;
    }

    /**
     * Liste de n-uplets de nombres : JSON [[...], ...] ou [...], ou texte « a,b,c,d; e,f,g,h ».
     */
    public static function parseCoordsList($text, $size) {
        $text = trim((string) $text);
        $data = json_decode($text, true);
        if (!is_array($data)) {
            $data = array();
            foreach (preg_split('/;/', $text) as $part) {
                if (trim($part) !== '') {
                    $data[] = array_map('trim', explode(',', $part));
                }
            }
        } elseif (count($data) > 0 && !is_array($data[0])) {
            $data = array($data);
        }
        $result = array();
        foreach ($data as $item) {
            if (!is_array($item) || count($item) != $size) {
                return array();
            }
            foreach ($item as $value) {
                if (!is_numeric($value)) {
                    return array();
                }
            }
            $result[] = array_map('floatval', array_values($item));
        }
        return $result;
    }

    public function execute($_options = array()) {
        $eqLogic = $this->getEqLogic();
        switch ($this->getLogicalId()) {
            case 'refresh':
                $params = array('action' => 'refresh');
                break;
            case 'refresh_rooms':
            case 'refresh_map':
                // Une seule demande de carte donne les pièces et l'image.
                $params = array('action' => 'get_map');
                break;
            case 'clean_room':
                if (!isset($_options['select']) || $_options['select'] === '') {
                    throw new Exception(__('Choisissez une pièce', __FILE__));
                }
                $params = array('action' => 'clean_rooms', 'rooms' => array(intval($_options['select'])));
                break;
            case 'clean_zones':
                // Message : [[x0, y0, x1, y1], ...] en mm, ou « x0,y0,x1,y1 » pour une zone
                $params = array('action' => 'clean_zones', 'zones' => self::parseCoordsList(isset($_options['message']) ? $_options['message'] : '', 4));
                if (count($params['zones']) == 0) {
                    throw new Exception(__('Zones attendues : [[x0,y0,x1,y1], ...] ou x0,y0,x1,y1', __FILE__));
                }
                break;
            case 'go_to':
                $point = self::parseCoordsList(isset($_options['message']) ? $_options['message'] : '', 2);
                if (count($point) != 1) {
                    throw new Exception(__('Point attendu : x,y (en mm)', __FILE__));
                }
                $params = array('action' => 'go_to', 'x' => $point[0][0], 'y' => $point[0][1]);
                break;
            case 'select_map':
                if (!isset($_options['select']) || $_options['select'] === '') {
                    throw new Exception(__('Choisissez une carte', __FILE__));
                }
                $params = array('action' => 'select_map', 'map_id' => intval($_options['select']));
                break;
            case 'map_edit':
                // Message JSON : {"op": "rename"|"merge"|"split"|"add_no_go"|"add_no_mop"|"add_wall"|"clear_virtual", ...}
                $edit = json_decode(isset($_options['message']) ? $_options['message'] : '', true);
                if (!is_array($edit) || !isset($edit['op'])) {
                    throw new Exception(__('Modification de carte invalide (JSON attendu avec « op »)', __FILE__));
                }
                $params = array_merge($edit, array('action' => 'map_edit'));
                break;
            case 'dnd_on':
            case 'dnd_off':
                $params = array('action' => 'dnd', 'enabled' => $this->getLogicalId() == 'dnd_on');
                break;
            case 'set_dnd_start':
            case 'set_dnd_end':
                $time = trim(isset($_options['message']) ? $_options['message'] : '');
                if (!preg_match('/^([01][0-9]|2[0-3]):[0-5][0-9]$/', $time)) {
                    throw new Exception(__('Heure attendue au format HH:MM', __FILE__));
                }
                $params = array('action' => 'dnd', ($this->getLogicalId() == 'set_dnd_start' ? 'start' : 'end') => $time);
                break;
            case 'clean_rooms':
                $ids = $eqLogic->resolveRooms(isset($_options['message']) ? $_options['message'] : '');
                if (count($ids) == 0) {
                    throw new Exception(__('Indiquez au moins une pièce (nom ou numéro)', __FILE__));
                }
                $params = array('action' => 'clean_rooms', 'rooms' => $ids);
                break;
            default:
                $siid = $this->getConfiguration('siid');
                if ($siid === '') {
                    return;
                }
                if ($this->getConfiguration('aiid') !== '') {
                    $params = array('action' => 'action', 'siid' => intval($siid), 'aiid' => intval($this->getConfiguration('aiid')));
                } elseif ($this->getConfiguration('setValue') !== '') {
                    $params = array('action' => 'set_property', 'siid' => intval($siid), 'piid' => intval($this->getConfiguration('piid')), 'value' => is_string($this->getConfiguration('setValue')) ? json_decode($this->getConfiguration('setValue'), true) : $this->getConfiguration('setValue'));
                } elseif ($this->getSubType() == 'slider' && isset($_options['slider']) && $_options['slider'] !== '') {
                    $params = array('action' => 'set_property', 'siid' => intval($siid), 'piid' => intval($this->getConfiguration('piid')), 'value' => intval($_options['slider']));
                } elseif ($this->getSubType() == 'select' && isset($_options['select']) && $_options['select'] !== '') {
                    $params = array('action' => 'set_property', 'siid' => intval($siid), 'piid' => intval($this->getConfiguration('piid')), 'value' => intval($_options['select']));
                } else {
                    return;
                }
        }
        $params['did'] = $eqLogic->getLogicalId();
        log::add('mydreame', 'debug', 'Commande ' . $this->getLogicalId() . ' : ' . json_encode(array_diff_key($params, array('did' => 1))));
        if (!mydreame::sendToDaemon($params)) {
            throw new Exception(__('Le démon ne répond pas', __FILE__));
        }
    }
}
