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

if (!isConnect('admin')) {
    throw new Exception('{{401 - Accès non autorisé}}');
}
?>
<div id="div_mydreameScan">
    <div style="margin-bottom:10px;">
        <a class="btn btn-default btn-sm" id="bt_mydreameRefreshDevices"><i class="fas fa-sync"></i> {{Interroger le compte Dreamehome}}</a>
        <span id="span_mydreameScanInfo" style="margin-left:10px;"></span>
    </div>
    <table class="table table-condensed table-bordered">
        <thead>
            <tr>
                <th>{{Nom}}</th>
                <th>{{Modèle}}</th>
                <th>{{En ligne}}</th>
                <th>{{Équipement Jeedom}}</th>
            </tr>
        </thead>
        <tbody id="tbody_mydreameDevices"></tbody>
    </table>
</div>

<script>
(function () {
    var ajaxUrl = 'plugins/mydreame/core/ajax/mydreame.ajax.php'

    function escapeHtml(text) {
        return String(text === null || text === undefined ? '' : text)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
    }

    function showError(message) {
        document.getElementById('span_mydreameScanInfo').innerHTML = '<span class="label label-danger">' + escapeHtml(message) + '</span>'
    }

    function render(devices) {
        var html = ''
        if (!devices || devices.length === 0) {
            html = '<tr><td colspan="4">{{Aucun appareil connu. Vérifiez que le démon est démarré et connecté, puis interrogez le compte.}}</td></tr>'
        }
        devices.forEach(function (device) {
            html += '<tr>'
            html += '<td>' + escapeHtml(device.name) + '</td>'
            html += '<td>' + escapeHtml(device.model) + '</td>'
            html += '<td>' + (device.online ? '<span class="label label-success">{{Oui}}</span>' : '<span class="label label-default">{{Non}}</span>') + '</td>'
            html += '<td>'
            if (device.eqLogic_id) {
                html += '<a href="index.php?v=d&m=mydreame&p=mydreame&id=' + encodeURIComponent(device.eqLogic_id) + '">' + escapeHtml(device.eqLogic_name) + '</a>'
            } else if (device.isVacuum) {
                html += '<a class="btn btn-success btn-xs bt_mydreameCreate" data-did="' + escapeHtml(device.did) + '"><i class="fas fa-plus-circle"></i> {{Créer}}</a>'
            } else {
                html += '<span class="label label-default">{{Non pris en charge (pas un aspirateur)}}</span>'
            }
            html += '</td></tr>'
        })
        document.getElementById('tbody_mydreameDevices').innerHTML = html
    }

    function call(action, data, success) {
        $.ajax({
            type: 'POST',
            url: ajaxUrl,
            data: Object.assign({ action: action }, data || {}),
            dataType: 'json',
            global: false,
            error: function (request, status, error) {
                showError(error || status)
            },
            success: function (result) {
                if (result.state != 'ok') {
                    showError(result.result)
                    return
                }
                success(result.result)
            }
        })
    }

    document.getElementById('bt_mydreameRefreshDevices').addEventListener('click', function () {
        document.getElementById('span_mydreameScanInfo').innerHTML = '<i class="fas fa-spinner fa-spin"></i> {{Interrogation en cours…}}'
        call('refreshDevices', {}, function (devices) {
            document.getElementById('span_mydreameScanInfo').innerHTML = ''
            render(devices)
        })
    })

    document.getElementById('tbody_mydreameDevices').addEventListener('click', function (event) {
        var button = event.target.closest('.bt_mydreameCreate')
        if (!button) {
            return
        }
        button.classList.add('disabled')
        call('createDevice', { did: button.getAttribute('data-did') }, function (result) {
            window.location.href = 'index.php?v=d&m=mydreame&p=mydreame&id=' + encodeURIComponent(result.id)
        })
    })

    call('getDevices', {}, render)
})()
</script>
