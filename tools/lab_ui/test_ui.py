"""Offline browser acceptance for the bundled 02 base + 01 synthetic experiment."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


def check(html, fixed=False):
    from playwright.sync_api import sync_playwright
    from build import bundle

    with sync_playwright() as p, TemporaryDirectory() as temp:
        browser = p.chromium.launch()
        page = browser.new_page(offline=True)
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.set_default_timeout(5000)
        page.goto(html.resolve().as_uri())
        assert page.evaluate('audio.paused && !playing && !sound.checked')
        assert page.locator('#sentences mark').count() == (0 if fixed else 4)
        if fixed:
            assert page.is_disabled('#issue')
            page.select_option('#filter', 'sentence')
            page.locator('#events button').nth(2).click()
        else:
            page.click('#issue')
        event = json.loads(page.inner_text('#detail'))
        if fixed:
            assert event['reason'] == 'short_known_speaker'
            assert event['beforeSpeaker'] == 'B'
            assert event['commitSpeaker'] == event['finalSpeaker'] == 'A'
        else:
            assert event['reason'] == 'low_quality'
        assert (event['cleanMs'], event['thresholdMs']) == (780, 900)
        page.select_option('#base', '1')
        assert 'Δ' in page.inner_text('#cards')
        page.click('#next')
        assert page.evaluate('position') > event['wallMs']
        page.click('#prev')
        assert page.evaluate('position') == event['wallMs']
        page.locator('#plot button').first.click()
        assert page.evaluate('position') == 400
        page.check('#sound')
        page.click('#play')
        page.wait_for_timeout(700)
        assert page.evaluate('audio.currentTime > 0.55 && position > 550')
        page.click('#play')
        assert page.evaluate('audio.paused')
        count = page.locator('#run option').count()
        for i in range(count):
            page.select_option('#run', str(i))
            assert page.locator('#sentences button').count()
        assert page.evaluate('Object.keys(samples).length') == 2
        report = Path(temp) / 'report.json'
        data = page.evaluate('reports[0][1]')
        data['runs'] = data['runs'][:1]
        data['runs'][0]['id'] = '</script><script>throw Error()</script>'
        report.write_text(json.dumps(data), encoding='utf8')
        page.set_input_files('#files', [report, report])
        page.locator('#run option').nth(count+1).wait_for(state='attached')
        artifact = Path(temp) / 'offline.html'
        bundle([report], artifact)
        page.goto(artifact.as_uri())
        assert page.locator('#sentences mark').count() == (0 if fixed else 4)
        assert page.is_disabled('#sound')
        try:
            bundle([report], artifact, [report])
        except ValueError:
            pass
        else:
            raise AssertionError('Unapproved audio was accepted')
        assert not errors, errors
        browser.close()
        print(f'Passed offline Chromium with {count} experiments')


if __name__ == '__main__':
    check(Path(sys.argv[1]), '--fixed' in sys.argv[2:])
