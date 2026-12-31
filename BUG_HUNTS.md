# Bug hunts

One Dominion expansion is checked at a time for recording mistakes. Next time, pick one that is not
listed here, or else the one checked longest ago.

## 2026-12-31: Prosperity (2nd edition)

Fixed:

- **Charlatan:** `log_complete_turn` did not treat Curses as Treasures. Guessed Treasure plays left
  them out, and a turn that named only Curses was treated as naming no Treasures.
- **Victory tokens:** `get_card_effects` left out tokens from Monument, Bishop, Collection and
  Investment unless a cause was given, although the card in a `VP_TOKEN` event is the source.
- **King's Court, Throne Room and Daimyo:** `log_complete_turn` counts each play as a separate copy,
  so a second copy left in hand got no `CLEANUP`. It now says when that may have happened. The totals
  cannot show whether it did, so nothing is guessed.

Checked, no bug found: King's Court on a Duration, Watchtower with a Curse from Blockade or Charlatan,
two players' Charlatans, Moat against Charlatan, Bishop and Vault for opponents, Clerk played as a
Reaction, Tiara on a Curse, Mint, and Investment trashing itself. The other cards only make ordinary
gains, trashes, draws or coins.

Left:

- Guessed Treasure plays use printed costs, so Quarry and Peddler can make the guess too high, while
  the warning only says it may be too low. Naming the Treasures avoids this.
- The guess assumes Bank and other variable Treasures have `plus_coin` 0 in the real card catalog.
  That was not checked, because the hunt did not use the real database.
- First edition cards that the second edition removed (such as Goons, Mountebank and Trade Route)
  were not checked.
- Not sure about: none of the second edition cards.
