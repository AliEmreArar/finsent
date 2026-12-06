<?php

declare(strict_types=1);

namespace FinSent;

/**
 * The brand mark where PHP writes the page itself: the two pages the owner opens from their mail,
 * the page of somebody who was not let in, and the mail. Those have no stylesheet and no script.
 * The app's own pages carry the drawing in their HTML and assets/brand-mark.js draws it again
 * with the market's data; here it is always the still drawing.
 */
final class Brand
{
    /**
     * The 22 px drawing, exactly what BrandMark.render({ size: 22, title: '' }) of
     * public/assets/brand-mark.js writes (backend/tests/js/brand-mark.test.js compares the two).
     * Every shape names its own fill and stroke, so it needs no CSS.
     */
    public const MARK = '<svg class="brand-mark" xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 22 22" aria-hidden="true"><polygon fill="#dcae57" stroke="none" points="7.5,7.5 7.5,7.9 19,2.15 19,1.75 15.5,0 4,5.75"/><polygon fill="#6b4a12" stroke="none" points="7.5,21.5 7.9,21.3 7.9,7.3 7.5,7.5 4,5.75 4,19.75"/><polygon fill="#dcae57" stroke="none" points="11,15 19,9.25 17,8.25 9,14"/><polygon fill="#f1d595" stroke="none" points="16,11.41 19,9.25 17,8.25 14,10.41"/><polygon fill="#bf8a2e" stroke="none" points="11,15 19,9.25 19,10.75 11,16.5"/><polygon fill="#bf8a2e" stroke="none" points="7.5,21.5 11,19.75 11,9.25 19,5.25 19,1.75 7.5,7.5"/></svg>';

    /** The picture of the browser tab and of a phone's home screen, for a page's head. */
    public const HEAD = '<meta name="theme-color" content="#0a0a0b"><link rel="icon" href="/favicon.ico" sizes="32x32"><link rel="icon" href="/favicon.svg" type="image/svg+xml"><link rel="apple-touch-icon" href="/apple-touch-icon.png">';

    /**
     * Mark and name for a mail. Mail programs drop inline SVG, so the F is table cells in the
     * mark's own golds: the light top bar, the stem with its dark side, the crossbar and the lit
     * tile at its tip. Fixed markup: nothing of a message is written into it.
     */
    public const MAIL = '<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse;margin:0 0 14px"><tr><td style="padding:0 9px 0 0;vertical-align:middle"><table role="presentation" cellpadding="0" cellspacing="0" border="0" style="border-collapse:collapse"><tr><td colspan="4" width="16" height="5" bgcolor="#dcae57" style="width:16px;height:5px;background:#dcae57;font-size:0;line-height:0;padding:0">&nbsp;</td></tr><tr><td width="2" height="3" bgcolor="#6b4a12" style="width:2px;height:3px;background:#6b4a12;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="4" height="3" bgcolor="#bf8a2e" style="width:4px;height:3px;background:#bf8a2e;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="6" height="3" style="width:6px;height:3px;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="4" height="3" style="width:4px;height:3px;font-size:0;line-height:0;padding:0">&nbsp;</td></tr><tr><td width="2" height="4" bgcolor="#6b4a12" style="width:2px;height:4px;background:#6b4a12;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="4" height="4" bgcolor="#bf8a2e" style="width:4px;height:4px;background:#bf8a2e;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="6" height="4" bgcolor="#dcae57" style="width:6px;height:4px;background:#dcae57;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="4" height="4" bgcolor="#f1d595" style="width:4px;height:4px;background:#f1d595;font-size:0;line-height:0;padding:0">&nbsp;</td></tr><tr><td width="2" height="8" bgcolor="#6b4a12" style="width:2px;height:8px;background:#6b4a12;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="4" height="8" bgcolor="#bf8a2e" style="width:4px;height:8px;background:#bf8a2e;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="6" height="8" style="width:6px;height:8px;font-size:0;line-height:0;padding:0">&nbsp;</td><td width="4" height="8" style="width:4px;height:8px;font-size:0;line-height:0;padding:0">&nbsp;</td></tr></table></td><td style="font-weight:700;font-size:16px;letter-spacing:-.01em;color:#f4f4f2;vertical-align:middle">FinSent</td></tr></table>';
}
