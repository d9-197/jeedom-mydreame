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
        if (config::byKey('email', __CLASS__) == '' || config::byKey('password', __CLASS__) == '') {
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

    public static function sendLogin() {
        log::add(__CLASS__, 'debug', 'Envoi du compte au démon (' . self::redact(config::byKey('email', __CLASS__)) . ')');
        return self::sendToDaemon(array(
            'action' => 'login',
            'email' => config::byKey('email', __CLASS__),
            'password' => config::byKey('password', __CLASS__),
            'region' => config::byKey('region', __CLASS__, 'eu'),
        ));
    }

    /**
     * Messages reçus du démon (voir core/php/jeeMydreame.php).
     */
    public static function handleDaemonMessage(array $message) {
        if (isset($message['account'])) {
            $account = $message['account'];
            $status = isset($account['status']) ? $account['status'] : 'unknown';
            config::save('account_status', $status, __CLASS__);
            if (isset($account['devices']) && is_array($account['devices'])) {
                config::save('account_devices', json_encode($account['devices']), __CLASS__);
            }
            log::add(__CLASS__, 'info', 'Compte Dreamehome : ' . $status
                . (isset($account['devices']) ? ', ' . count($account['devices']) . ' appareil(s)' : ''));
            if ($status == 'auth_failed') {
                message::add(__CLASS__, __('Connexion au compte Dreamehome refusée : vérifiez e-mail, mot de passe et région', __FILE__), '', 'authFailed');
            } else {
                message::removeAll(__CLASS__, 'authFailed');
            }
        }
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

    public function execute($_options = array()) {
        // Les commandes d'action arrivent en phase 4.
    }
}
