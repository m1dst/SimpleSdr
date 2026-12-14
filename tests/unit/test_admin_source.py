"""Parsing OpenWebRX's bookmark editor page (admin_source.parse_bookmark_table)."""
import pytest

from simplesdr.admin_source import parse_bookmark_table
from simplesdr.config import Config, ConfigError

UPSTREAM = """
<table class="table" data-modes='{"am": "AM"}'>
    <tr><th>Name</th><th class="frequency">Frequency</th><th>Modulation</th><th>Actions</th></tr>
    <tr data-id="140213">
        <td data-editor="name" data-value="Tower &amp; Ground">Tower &amp; Ground</td>
        <td data-editor="frequency" data-value="124500000" class="frequency">124.5 MHz</td>
        <td data-editor="modulation" data-value="am">AM</td>
        <td><button type="button" class="btn btn-sm btn-danger bookmark-delete">delete</button></td>
    </tr>
    <tr data-id="140214">
        <td data-editor="name" data-value="Radio &quot;One&quot;">Radio "One"</td>
        <td data-editor="frequency" data-value="98400000" class="frequency">98.4 MHz</td>
        <td data-editor="modulation" data-value="wfm">WFM</td>
        <td></td>
    </tr>
</table>
"""

PLUS = """
<table class="table"><tr><th>Name</th></tr>
    <tr data-id="1">
        <td data-editor="name" data-value="DMR Rpt">DMR Rpt</td>
        <td data-editor="frequency" data-value="439112500" class="frequency">439.1125 MHz</td>
        <td data-editor="modulation" data-value="dmr">DMR</td>
        <td data-editor="underlying" data-value="nfm">NFM</td>
        <td data-editor="description" data-value="Local &lt;b&gt;repeater&lt;/b&gt;">Local</td>
        <td data-editor="scannable" data-value="true">&check;</td>
        <td><button>delete</button></td>
    </tr>
</table>
"""


def test_upstream_table():
    assert parse_bookmark_table(UPSTREAM) == [
        {"name": "Tower & Ground", "frequency": "124500000", "modulation": "am"},
        {"name": 'Radio "One"', "frequency": "98400000", "modulation": "wfm"},
    ]


def test_plus_table_ignores_extra_columns():
    assert parse_bookmark_table(PLUS) == [
        {"name": "DMR Rpt", "frequency": "439112500", "modulation": "dmr"},
    ]


def test_unescaped_quote_in_name():
    # what OpenWebRX 1.2.2 really sends for a name with a double quote (no escaping)
    html = ('<tr data-id="9"><td data-editor="name" data-value="Radio "One"">Radio "One"</td>'
            '<td data-editor="frequency" data-value="98400000">98.4 MHz</td>'
            '<td data-editor="modulation" data-value="wfm">WFM</td></tr>')
    assert parse_bookmark_table(html) == [{"name": 'Radio "One"', "frequency": "98400000", "modulation": "wfm"}]


def test_empty_and_incomplete_rows():
    assert parse_bookmark_table('<tr class="emptytext"><td colspan="4">No bookmarks</td></tr>') == []
    assert parse_bookmark_table('<tr data-id="1"><td data-editor="name" data-value="x"></td></tr>') == []
    assert parse_bookmark_table("<html><body>login form</body></html>") == []


def test_admin_config_needs_both_values():
    with pytest.raises(ConfigError):
        Config.from_env({"OWRX_ADMIN_USER": "admin"})
    with pytest.raises(ConfigError):
        Config.from_env({"OWRX_ADMIN_PASSWORD": "pw"})
    cfg = Config.from_env({"OWRX_ADMIN_USER": " admin ", "OWRX_ADMIN_PASSWORD": " p w "})
    assert (cfg.owrx_admin_user, cfg.owrx_admin_password) == ("admin", " p w ")


def test_secrets_not_in_repr():
    cfg = Config(owrx_admin_user="admin", owrx_admin_password="hunter2", owrx_magic_key="magic")
    assert "hunter2" not in repr(cfg) and "magic" not in repr(cfg)
