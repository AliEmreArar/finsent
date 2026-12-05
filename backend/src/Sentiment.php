<?php

declare(strict_types=1);

namespace FinSent;

/**
 * The one sentiment reading of a disclosure: an LLM's when there is one, otherwise the lexicon's.
 *
 * The view v_sentiment says the same and stays the way to ask about every disclosure at once. For
 * the disclosures of one symbol, or one page of a list, it is the wrong tool on a database that
 * cannot look into a view: TiDB builds the whole view (half a million rows, two seconds, about
 * two thousand request units) to find the few hundred rows a symbol has. Written against the
 * table, both joins are primary-key lookups. Measured on 2026-12-03 for THYAO (442 disclosures),
 * the rows being the same either way: 2.2 s -> 0.10 s on the always-on copy's database and
 * 0.45 s -> 0.02 s on MySQL at home.
 */
final class Sentiment
{
    /**
     * SQL: joins the reading as `s` to the rows of alias `$of` (any table with a disclosure_id).
     * `sx` is taken as an alias too. With `$required`, a disclosure without a reading is left out
     * (what JOIN v_sentiment did); without it, it stays, with NULLs (LEFT JOIN v_sentiment). A
     * disclosure scored by two LLM providers gives two rows, as in the view.
     */
    public static function join(string $of = 'd', bool $required = false): string
    {
        if (!preg_match('/^[a-z][a-z0-9_]*$/', $of)) {
            throw new \InvalidArgumentException('a table alias is letters, digits and _');
        }
        return "LEFT JOIN disclosure_sentiment sx ON sx.disclosure_id = $of.disclosure_id AND sx.provider <> 'lexicon' "
            . ($required ? 'JOIN' : 'LEFT JOIN')
            . " disclosure_sentiment s ON s.disclosure_id = $of.disclosure_id AND s.provider = COALESCE(sx.provider, 'lexicon')";
    }
}
