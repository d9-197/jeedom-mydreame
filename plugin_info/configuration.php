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

require_once dirname(__FILE__) . '/../../../core/php/core.inc.php';
include_file('core', 'authentification', 'php');
if (!isConnect()) {
    include_file('desktop', '404', 'php');
    die();
}
$statusLabels = array(
    'connected' => array('success', __('Connecté', __FILE__)),
    'starting' => array('info', __('Démarrage', __FILE__)),
    'stopped' => array('default', __('Démon arrêté', __FILE__)),
    'auth_failed' => array('danger', __('Identifiants refusés', __FILE__)),
    'missing_credentials' => array('warning', __('Identifiants manquants', __FILE__)),
    'error' => array('danger', __('Erreur, voir le log mydreame_daemon', __FILE__)),
    'not_connected' => array('warning', __('Démon non connecté au compte', __FILE__)),
);
$status = config::byKey('account_status', 'mydreame', 'stopped');
$label = isset($statusLabels[$status]) ? $statusLabels[$status] : array('default', $status);
$devices = mydreame::getStoredDevices();
?>
<?php
// Jeedom n'affiche ses boutons Documentation et Changelog que pour un plugin installé
// depuis une source (Market, GitHub...) ; installé à la main (git clone), il n'y en a
// pas : les liens sont donc aussi donnés ici.
$pluginInfo = json_decode(file_get_contents(__DIR__ . '/info.json'), true);
?>
<div style="margin-bottom:10px;">
    <a class="btn btn-primary btn-sm" target="_blank" rel="noopener" href="<?php echo htmlspecialchars($pluginInfo['documentation']); ?>"><i class="fas fa-book"></i> {{Documentation}}</a>
    <a class="btn btn-info btn-sm" target="_blank" rel="noopener" href="<?php echo htmlspecialchars($pluginInfo['changelog']); ?>"><i class="fas fa-file-code"></i> {{Changelog}}</a>
</div>
<form class="form-horizontal">
    <fieldset>
        <?php
        $statuses = config::byKey('account_statuses', 'mydreame', array());
        if (!is_array($statuses)) {
            $statuses = json_decode((string) $statuses, true) ?: array();
        }
        $daemonState = mydreame::deamon_info()['state'];
        for ($i = 0; $i < mydreame::MAX_ACCOUNTS; $i++) {
            $suffix = mydreame::accountSuffix($i);
            if ($daemonState != 'ok') {
                $accountStatus = 'stopped';
            } elseif (isset($statuses[(string) $i])) {
                $accountStatus = $statuses[(string) $i];
            } else {
                $accountStatus = ($i == 0) ? $status : '';
            }
            $accountLabel = isset($statusLabels[$accountStatus]) ? $statusLabels[$accountStatus] : array('default', $accountStatus);
        ?>
        <legend><i class="fas fa-user"></i> {{Compte Dreamehome}} <?php echo $i + 1; ?><?php if ($i > 0) { echo ' <small>({{facultatif}})</small>'; } ?></legend>
        <div class="form-group">
            <label class="col-md-4 control-label">{{E-mail}}</label>
            <div class="col-md-4">
                <input class="configKey form-control" data-l1key="email<?php echo $suffix; ?>" autocomplete="off"/>
            </div>
        </div>
        <div class="form-group">
            <label class="col-md-4 control-label">{{Mot de passe}}
                <sup><i class="fas fa-question-circle tooltips" title="{{Un compte créé avec Google ou Apple doit d'abord avoir un mot de passe défini dans l'application Dreamehome}}"></i></sup>
            </label>
            <div class="col-md-4">
                <input type="password" class="configKey form-control" data-l1key="password<?php echo $suffix; ?>" autocomplete="new-password"/>
            </div>
        </div>
        <div class="form-group">
            <label class="col-md-4 control-label">{{Région}}</label>
            <div class="col-md-4">
                <select class="configKey form-control" data-l1key="region<?php echo $suffix; ?>">
                    <option value="eu">{{Europe}}</option>
                    <option value="us">{{Amérique}}</option>
                    <option value="cn">{{Chine}}</option>
                    <option value="ru">{{Russie}}</option>
                    <option value="sg">{{Asie (Singapour)}}</option>
                    <option value="in">{{Inde}}</option>
                </select>
            </div>
        </div>
        <?php if ($accountStatus != '') { ?>
        <div class="form-group">
            <label class="col-md-4 control-label">{{État de la connexion}}</label>
            <div class="col-md-4">
                <span class="label label-<?php echo $accountLabel[0]; ?>"><?php echo $accountLabel[1]; ?></span>
            </div>
        </div>
        <?php } ?>
        <?php } ?>
        <legend><i class="fas fa-robot"></i> {{Appareils}}</legend>
        <?php if (count($devices) == 0) { ?>
        <div class="form-group">
            <div class="col-md-8 col-md-offset-4">{{Aucun appareil connu pour l'instant}}</div>
        </div>
        <?php } ?>
        <?php if (count($devices) > 0) { ?>
        <div class="form-group">
            <label class="col-md-4 control-label">{{Appareils}}</label>
            <div class="col-md-6">
                <?php foreach ($devices as $device) { ?>
                    <div><?php echo htmlspecialchars((string) $device['name']) . ' (' . htmlspecialchars((string) $device['model']) . ')'
                        . (isset($device['account']) ? ' - compte ' . (intval($device['account']) + 1) : ''); ?></div>
                <?php } ?>
            </div>
        </div>
        <?php } ?>

        <legend><i class="fas fa-cogs"></i> {{Démon}}</legend>
        <div class="form-group">
            <label class="col-md-4 control-label">{{Port du socket interne}}</label>
            <div class="col-md-2">
                <input class="configKey form-control" data-l1key="socketport" placeholder="<?php echo mydreame::DEFAULT_SOCKET_PORT; ?>"/>
            </div>
        </div>
    </fieldset>
</form>
