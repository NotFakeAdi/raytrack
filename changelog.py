"""What changed, per release, announced once each.

Written by hand rather than read from git. Railway builds do not reliably carry
a .git directory, and commit subjects are written for whoever maintains the code
rather than for the room reading the message.

A LIST, newest first, rather than one growing batch. The first version of this
kept a single set of notes and reposted the whole thing every time, so the
second announcement was the first one again -- and anybody reading it had to
work out which lines were new. Each push adds an entry; only entries newer than
the last one announced are sent.

Goes to the chats named in TELEGRAM_CHAT_IDS only. Everywhere else the bot is a
tool somebody was handed, and release notes for it are noise.
"""

RELEASES = [
    {
        "version": "2026.12.23.589",
        "headline": "Solana buy alerts survive a restart",
        "fixed": [
            "After several restarts Helius refused the bot's new address, so Solana buys stopped arriving while commands still answered. The bot now moves its old connection to the new address.",
        ],
    },
    {
        "version": "2026.12.23.588",
        "headline": "Watch as many tokens as you like",
        "changed": [
            "The limit of 10 watched tokens per chat is gone, and so is the limit of 25 tracked tokens.",
            "The watchlist opens in pages of 8 with arrows, so every token keeps its row and its button.",
        ],
        "fixed": [
            "The 30m, 2h, 24h, Custom and No thanks buttons under a pasted token did nothing. They work again.",
        ],
    },
    {
        "version": "2026.12.19.587",
        "headline": "An add and a repeat buy are told apart again",
        "changed": [
            "A wallet adding to a position still reads as an add when its earlier buys could not be read.",
            "A buy the room has already been shown reads as a repeat buy, not as an add.",
        ],
    },
    {
        "version": "2026.12.19.586",
        "headline": "A wallet adding to a position is an ADD again",
        "changed": [
            "A top-up on a position the bot cannot read the history of is headed as an add, not as a fresh buy.",
            "The sample alert carries the stablecoin figure the real alerts carry.",
        ],
    },
    {
        "version": "2026.12.19.586",
        "headline": "Watchlist addresses and countdowns are back in each row",
        "changed": [
            "Each watch shows its full tap-to-copy contract address, remaining time or no end, market cap, move, alert count and tracking cadence.",
        ],
    },
    {
        "version": "2026.12.19.585",
        "headline": "A more consistent dashboard",
        "changed": [
            "Dashboard pages use consistent typography, panel spacing and workspace controls. Pulse, Tokens, Wallet Detail and Health also have refreshed layouts.",
        ],
    },
    {
        "version": "2026.12.19.584",
        "headline": "A shorter Telegram watchlist",
        "changed": [
            "The Telegram watchlist shows market cap, the move since watching and alert counts in a shorter list, with tracking details in each token's settings.",
        ],
    },
    {
        "version": "2026.12.18.583",
        "headline": "Clearer watch confirmations, holder scans and fresh buys",
        "changed": [
            "Watch confirmations lead with the token, alert coverage, starting market cap, and duration.",
            "Holder scans lead with wallet activity and exposure, with the full breakdown one tap away.",
            "Fresh-buy alerts show wallet age separately from prior token buys and activity since the watch started.",
        ],
    },
    {
        "version": "2026.11.25.582",
        "headline": "The bot stops building a wallet record nobody asked for",
        "changed": [
            "Background candle fetching is off. The entry-timing and MFE cells on a wallet page stay empty until something asks for them, instead of three calls every twenty seconds for ever.",
            "Winner excavation is off. It dug nothing at all over the last day and was the heaviest provider user in the loop.",
            "Roster upkeep is off: no more rescoring every known wallet in the background, and no more working out who traded alongside whom. Good Wallets members are untouched -- only the machinery that kept re-deriving them stops.",
            "Scanning, bulk scanning, watching and alerts are unchanged. Everything switched off here ran BETWEEN scans to build a permanent record; the store had reached 10.8 GB and that record is what it was holding.",
            "Each one is a switch, not a deletion. Setting CANDLES_ENABLED, EXCAVATION_ENABLED or ROSTER_UPKEEP_ENABLED to 1 brings one back, and /health lists which are on.",
        ],
    },
    {
        "version": "2026.09.25.581",
        "headline": "Good Wallets now check open bags, balance, trade pace and ape size",
        "changed": [
            "Open losses: a wallet is no longer good when the bags it still holds are down by half or more of its realised profit. Rugs it never sold now count against it.",
            "Empty wallet: a wallet holding under $1,000 right now is no longer good. Its balance is re-read twice a day.",
            "Bot pace: a wallet making more than 20 trades a day on the days it trades is treated as a bot.",
            "Ape size: most of a wallet's buys must be at least $1K into tokens under a $500K market cap, or $3K above that.",
            "Wallets already on Good Wallets that fail a check are removed and marked \"by the filters\" (pace: \"bot rule\"). Add back still works. Every wallet is re-checked over the next few hours, Good wallets first.",
        ],
    },
    {
        "version": "2026.09.25.580",
        "headline": "Watches from before .579 get their alerts too",
        "changed": [
            "Watches whose tracking ran out under the old 24-hour default now get tracking switched back on with your preset, so they show a 🔔 too. Watches you paused or stopped tracking on yourself are left as you set them.",
        ],
    },
    {
        "version": "2026.09.25.579",
        "headline": "/watch now switches its alerts on",
        "changed": [
            "Watching a token now turns tracking on as well, so the watchlist shows a 🔔 instead of a 🔕. The new card says \"Tracking on\".",
            "Tracking starts with your preset: whale buy, dormant, fresh wallet, DCA / add, partial sell, full exit and smart money, checked every 1h and 6h. It costs no extra lookups.",
            "Tracking runs as long as the watch does: until /unwatch for a bare /watch, or for the length you typed. /unwatch turns it off.",
            "The Set alerts form has a new \"Until I stop\" option, picked by default. 1h to 7d are still there.",
        ],
    },
    {
        "version": "2026.09.25.578",
        "headline": "Watch a token for as long as you like",
        "changed": [
            "/watch CA with no length now watches until you send /unwatch. It used to stop after 6 hours.",
            "A typed length is no longer capped at 14 days: /watch CA 300d watches for 300 days. /watch CA forever also works.",
            "Cards, the watchlist and the dashboard show \"no end\" for a watch that runs until you stop it.",
        ],
    },
    {
        "version": "2026.09.25.577",
        "headline": "Bot wallets are taken off Good Wallets",
        "changed": [
            "A wallet whose winning trades are mostly tiny (half of them under +15%) is now flagged as bot-like. Bots grind small fixed gains into a high win rate, like the 5-7% wallets showing an 80% win rate, and nobody copying from an alert keeps a 6% gain.",
            "Bot-like wallets and sub-5-minute scalpers are never added to Good Wallets, and the ones already there are removed. Every wallet is re-checked under the new rule over the next few hours, Good wallets first.",
            "Removed bots appear in the Removed list on the Good wallets page, marked \"by the bot rule\". Add back still works; a wallet you add back is never removed by the rule again.",
        ],
    },
    {
        "version": "2026.09.25.576",
        "headline": "The bot uses far less memory",
        "changed": [
            "Large database sorts now spill to a temporary file instead of being held entirely in memory. Some background passes were holding tens of GB of RAM while they ran, and memory was most of the hosting bill.",
            "The health page now shows how much memory the bot is using, and how much of it is the bot itself versus the disk cache.",
        ],
    },
    {
        "version": "2026.09.25.575",
        "headline": "The bot keeps answering while a full disk is cleared",
        "changed": [
            "When the disk is full at startup, the bot deletes the tables it no longer uses to make room. That deletion now runs in the background. Before, the bot stopped answering until it finished: after the last release it gave no response for over an hour while it removed the funding and transfer tables.",
        ],
    },
    {
        "version": "2026.09.25.574",
        "headline": "Funding links and token transfers are gone, and the space they took is freed",
        "changed": [
            "RayTrack no longer records token transfers (tokens moved out, airdrops, mints) or funding links (who sent a wallet its money, shared funders, funding clusters). The five database tables that held them are deleted when the bot starts. They were about 7.7 GB of a 17 GB store, and the volume had filled up.",
            "Gone with them: the Moved out, Airdrop and Mint alerts and their settings; the Funded row on big-buy cards; the Inflows and Funding sections and the Shared funders panel on wallet pages; the funder lines on the token map; funding links between wallets on the Operators page; and the Not a trader class in Wallet Cleanup.",
            "Wallets are now linked only by the same deployer, buying together within seconds, and trading the same tokens. A token a wallet sent away now shows as still held on its wallet page.",
            "/scan's bundle check and /toptraders' sent-away check still read the transaction they are looking at, and store nothing.",
        ],
    },
    {
        "version": "2026.09.25.573",
        "headline": "No more 4-minute freeze after a release",
        "changed": [
            "Right after the last release the bot froze for about 4.5 minutes. A background search for charts to fill grouped every trade from the last six months and held the database's write lock while doing it, so every write, including ones on the bot's main thread, had to wait. That search now reads only the newest trades.",
            "Background work now waits for a free read connection instead of taking the write lock, and the token-naming step no longer writes from the bot's main thread.",
        ],
    },
    {
        "version": "2026.09.25.572",
        "headline": "No more multi-minute freezes from wallet profiling",
        "changed": [
            "Every 10 minutes the bot looked for wallets without a profile by counting every trade on record, on the thread that serves every page and alert. On production that froze the whole bot for about 3.5 minutes each time. The lookup now runs at most every 6 hours, in the background, and its list feeds the passes in between.",
        ],
    },
    {
        "version": "2026.09.25.571",
        "headline": "A scan's wallets show right under the category you click; pages no longer queue behind background work",
        "changed": [
            "On a Discovery scan, clicking Whales, Rich, Dormants or Freshies now shows that category's wallets straight under the tiles. The Top candidates cards moved below the list: they sat in between, so the wallets were off screen.",
            "Pages now always have database connections of their own. Background work (building lists, upkeep) can no longer take every connection, and a page's small reads wait at most 2 seconds instead of 15. Right after the last release, the scan queue's 11 small reads took 66 seconds because background reads held every connection.",
            "The operations check of each chain's newest trade reads only the newest trades. It was reading every Solana trade (174 seconds).",
            "Discovery's live chart now picks its candle size from how old the coin's pool is: 1-minute candles under 2 hours old, 5-minute under 12 hours, 15-minute after that. A coin an hour old used to show four 15-minute candles squeezed against the right edge of an empty chart. The note above the chart says which size is shown.",
        ],
    },
    {
        "version": "2026.09.25.570",
        "headline": "Pages open straight away after a release; one background read no longer chokes the disk",
        "changed": [
            "A background check of tracked wallets' new trades was reading every Solana trade on record each time, instead of only the new ones. One read took up to 9 minutes and slowed every page, Discovery and its wallet categories included. It now reads only the new trades.",
            "All wallets and Good wallets now keep their last built copy, so right after a release they open with that copy straight away while a fresh one builds. Before, the first visit after each release waited 1-5 minutes. Both are also built as soon as the bot starts, instead of after its first round of upkeep.",
            "The health report's table counts are refreshed every hour instead of every 10 minutes: each count reads the biggest tables in full.",
        ],
    },
    {
        "version": "2026.09.25.569",
        "headline": "The earlier look is back, and heavy pages can no longer freeze the bot",
        "changed": [
            "The dashboard looks as it did before the cubes.cafe change: the violet-black colours, the Geist font, gradient numbers and pill buttons. The only part kept from cubes.cafe is Pulse's banner, which now has a rounded frame with small corner marks and a faint dot grid.",
            "When the dashboard's heavy pages were using every database read connection, the bot's main thread queued behind them. That froze every page and even delayed live alert delivery by 2-6 seconds. One connection is now always kept for the main thread, and if even that one is busy it reads through the main connection immediately instead of waiting.",
            "Good wallets is now built when the bot starts and kept up to date while the page is in use. Its first load after the last restart took 81 seconds.",
            "The first few minutes after any release are still slower than normal while the bot catches up.",
        ],
    },
    {
        "version": "2026.09.25.568",
        "headline": "The dashboard takes its look from cubes.cafe",
        "changed": [
            "Pure black background with neutral greys instead of violet. White is now the action colour: the main buttons and the chosen option in every switch are white with dark text, and the page you are on is lit white in the menu. Blue is kept for links only.",
            "Titles and big numbers use Space Grotesk, with Inter for everything else. Numbers are plain white again, so money still shows green or red. Each page title has a small grey label above it, led by a short line.",
            "Pulse opens with a framed panel like cubes.cafe's: rounded corners, corner marks and a faint dot grid. The top bar is near-solid black. Light mode follows cubes.cafe's own light theme.",
        ],
    },
    {
        "version": "2026.09.25.567",
        "headline": "One slow list no longer holds up every page",
        "changed": [
            "All wallets was being built again for every request that found it out of date, including the page's own refresh. Five copies ran at once, each over 30 seconds, and used up every database connection the dashboard reads through, so Good wallets took 53-105 seconds and other pages waited too. Now only one build runs, and everyone asking at that moment gets its result.",
            "All wallets is built when the bot starts and kept up to date while the dashboard is in use, so opening it shows the list straight away. After Run check now or Track, the page keeps showing the current list while the new one builds, instead of going blank.",
            "The wallet history reader no longer waits on the database on the bot's main thread. Those waits were freezing every page for 2-6 seconds at a time, several times an hour.",
        ],
    },
    {
        "version": "2026.09.25.566",
        "headline": "The dashboard takes its look from coinquant.ai",
        "changed": [
            "The dashboard opens dark by default, in coinquant's violet-black: dark cards with a fine edge, soft white text and indigo as the one action colour. Light is still one press away on the top bar.",
            "Titles and headline numbers use one clean font at regular weight. Counts and rates are drawn in coinquant's violet-to-aqua gradient. Money still shows green or red, and warnings amber.",
            "Each page title has a small aqua label above it, buttons are rounded pills, and a faint violet glow sits behind the top of every page. Pulse opens with a glowing hero instead of the solid blue banner.",
        ],
    },
    {
        "version": "2026.09.25.565",
        "headline": "Recent plays say only what the record shows; scan records load once",
        "changed": [
            "A token sold with no recorded buy now says \"sold · no buy on record\" instead of \"sold all\" beside 0 buys. A partly sold play never shows 100%, and one 90% or more sold says \"mostly sold\".",
            "A scan's records are built once even when the page asks again, and later opens show the last copy straight away while a fresh one builds. A cold build took 68 seconds and a retry started a second one beside it.",
            "The health report now shows where slow wallet pages spend their time, and the transaction-read counter added in the last release.",
        ],
    },
    {
        "version": "2026.09.25.564",
        "headline": "Busy wallets are read past other bots' failed transactions",
        "changed": [
            "Some wallets are named in thousands of other bots' failed transactions every hour. The history reader counted those against its budget, so it stopped after about an hour of such a wallet's history with almost no trades found. It now skips them and fills each page with real transactions, so it reads much further back on the same budget.",
            "The health report now counts how many transactions were sent to be read and how many came back, to check whether Solana's newer transaction format is being missed.",
        ],
    },
    {
        "version": "2026.09.25.563",
        "headline": "Pages open without refreshing twice",
        "changed": [
            "When a page took longer than 45 seconds to build, the dashboard gave up and waited several minutes before asking again, so you had to refresh by hand. It now asks again within 3 seconds, by which time the server has usually finished.",
            "Pages that were opened before (the Command Centre, wallet pages, API usage) now show their last copy straight away and refresh it in the background, instead of making you wait for a full rebuild every time it expires.",
        ],
    },
    {
        "version": "2026.09.25.562",
        "headline": "Wallet pages show plays, not single trades, and load faster",
        "changed": [
            "Recent trades is now Recent plays: one row per token, latest activity first, saying whether the wallet still holds it, sold part or sold all, what it put in, how much of what it bought it sold, and the result. No more swap-by-swap list.",
            "The leader/follower check behind a wallet page read every buy of every other wallet in each token, which took up to 75 seconds. It now reads only the two hours around this wallet's first buy, with the same result.",
        ],
    },
    {
        "version": "2026.09.25.561",
        "headline": "Wallet pages show recent trades, and open much faster",
        "changed": [
            "A wallet's page now shows its recent trades where Wins &amp; losses was: the 10 newest buys and sells, newest first, with the size, what each did (new position, added, or the realised P&amp;L and how much was sold), the market cap at the trade and the transaction. Show more adds 10 at a time. Every win and loss is still under Full analysis.",
            "A wallet page's profile took up to 100 seconds: one read went through every closed position on Solana to find one wallet's. It now reads only that wallet's positions.",
            "The operations coverage check, which read for up to 2.5 minutes, keeps its answer for 10 minutes instead of asking again every time.",
        ],
    },
    {
        "version": "2026.09.25.560",
        "headline": "Health now shows which pages are slow",
        "changed": [
            "The health report lists the slowest dashboard pages, with how long each takes and how much of that is the database, and names any single database read that takes a second or more. A slow page can now be measured on the live site instead of guessed at.",
        ],
    },
    {
        "version": "2026.09.25.559",
        "headline": "The bot answers sooner after a restart",
        "changed": [
            "The operations digest, written at every start-up, was put together on the bot's main loop. Its counts took up to 108 seconds on a freshly started database, and the bot answered nothing meanwhile. It is now put together in the background.",
        ],
    },
    {
        "version": "2026.09.25.558",
        "headline": "Incoming transactions and database upkeep no longer pause the bot",
        "changed": [
            "Each incoming transaction's sample and its transfers are saved in the background. While another job was writing, saving them had paused the whole bot for up to 8 seconds.",
            "The database's write log is folded back into the main file every 10 seconds without blocking anything. Doing it inside ordinary saves made some saves take 1-9 seconds, and the hourly clean-up held everything for 15 seconds waiting on readers.",
        ],
    },
    {
        "version": "2026.09.25.557",
        "headline": "Good wallets opens at once, and restarts no longer freeze the bot",
        "changed": [
            "Good wallets worked out every row's win rates from its full trade history again every ten minutes, while the page waited. Now the last figures, at most an hour old, show straight away and are refreshed in the background. Only the first visit after a restart still waits for them.",
            "Three jobs that froze the whole bot for 13-22 seconds after every restart (two history-queue updates and a database checkpoint) now run in the background.",
            "Trimming old buy-outcome rows now deletes in small batches instead of one long delete per wallet that made incoming transactions wait.",
            "The log of outside API calls is written in the background. It had paused the whole bot for up to 9 seconds while it saved.",
        ],
    },
    {
        "version": "2026.09.25.556",
        "headline": "Pages no longer wait in line behind the bot's own work",
        "changed": [
            "Every page, alert and background job used to read the database through one shared connection, one at a time, so a dashboard page waited behind every incoming transaction and every background pass. Reads now have their own connections and run alongside the bot's writes instead of queueing behind them.",
            "The background count of the biggest tables now reads every table in small pieces, including the three it still read in one go (wallet links, wallet profiles and alert scores).",
        ],
    },
    {
        "version": "2026.09.25.555",
        "headline": "A background count no longer holds up pages and alerts",
        "changed": [
            "The background count of the biggest tables now works in smaller pieces and steps aside after each one. It had been holding the database for seconds at a time, so pages timed out and incoming transactions waited behind it.",
        ],
    },
    {
        "version": "2026.09.25.554",
        "headline": "Good wallets by realised P&amp;L, and the 30-day record on every row",
        "changed": [
            "Good wallets has a row of buttons across the top of the roster: All, Under $2k, $2k-5k, $5k-10k, $10k-50k, $50k-100k and $100k+, each with its count. Press one to list only those wallets. A wallet whose P&amp;L is not known is in its own button, never counted as $0.",
            "A wallet with too few 30-day closes for a win rate now shows its 30-day tally instead of \"no 30D\", for example \"30D 1 of 2 won\". One seen for less than 30 days shows the days it was seen, for example \"30D 69% · 20d seen\".",
        ],
    },
    {
        "version": "2026.09.25.553",
        "headline": "Alerts scale with the buy: $10k+ is a BIG BUY with its chart",
        "changed": [
            "Buys of $10k or more say BIG BUY on the first line and arrive with the token's price chart as a large picture above the card. If the chart cannot be drawn within a few seconds, the card goes without it.",
            "$5k-$10k buys keep the full card: the market box, the Wallet box, the Signals box (funder and its Tx, linked wallets, early wins) and the closing verdict.",
            "$1k-$5k buys get the detailed card: what the wallet got and its share of the market cap, 24h volume, the Wallet box and the verdict.",
            "Watch alerts of $1k+ have a row of buttons to open the token on GMGN, Photon and Birdeye.",
        ],
    },
    {
        "version": "2026.09.25.552",
        "headline": "Big watch alerts: a clickable funder, its Tx, and more on the buy",
        "changed": [
            "Watch alerts of $5k+: in Signals, the wallet that funded the buyer is now a link, followed by a Tx link to the funding transaction and what it sent.",
            "Watch alerts of $1k+: the top box also says how many tokens the wallet got and the buy as a share of the market cap, and the token's 24h volume.",
            "A wallet with no recent form now reads \"Lifetime unproven\" instead of \"Form lifetime unproven\", and the closing 🧭 line no longer repeats a verdict already said at the top.",
        ],
    },
    {
        "version": "2026.09.25.551",
        "headline": "Faster pages, and a cleaner win rate on Good wallets",
        "fixed": [
            "Pages could take 40-50 seconds to load. The wallet-history worker was saving each page of history in a way that froze the whole web server whenever another job was busy with the database. It now saves in the background, so pages keep answering.",
        ],
        "changed": [
            "Good wallets: the win-rate column lists only windows that were actually measured, and they wrap onto a second line instead of being cut off (no more \"60D — · 90D —\" or \"90D 5...\").",
            "Good wallets: a wallet with no trades closed in the chosen window shows its longest measured record (or lifetime) as the figure, labelled, for example \"Lifetime · no 30D\". Realised P&amp;L no longer prints \"30D —\".",
        ],
    },
    {
        "version": "2026.09.25.550",
        "headline": "The dashboard has a new look, modelled on monid.ai",
        "changed": [
            "New typefaces: page titles and headline figures use Outfit, and small labels use JetBrains Mono.",
            "One electric blue on a clean white page. The light theme is now the default; the moon button in the top bar switches to dark, and dark has the same blue.",
            "Each page title has a small label above it naming its section, the page you are on is a pale blue pill in the sidebar, and the chosen option in a filter is a solid blue pill.",
            "Pulse opens with a blue banner, and the sign-in screen has a headline.",
        ],
    },
    {
        "version": "2026.09.25.549",
        "headline": "Good wallets' win-rate chart opens each wallet",
        "changed": [
            "Good wallets: every bar in Win rate by wallet is now a link. Click a wallet's bar or name to open its page.",
        ],
    },
    {
        "version": "2026.09.25.548",
        "headline": "New clears reliably, and quiet good wallets show a win rate",
        "fixed": [
            "A good wallet could stay marked New after you opened it: if the bot was restarting at that moment, the message saying you had opened it was lost and never re-sent. It is now retried, and expanding a row's details on Good wallets also clears New straight away.",
        ],
        "changed": [
            "Good wallets: a wallet that closed no trades in the chosen window (30D, 60D or 90D) still shows a dash there, and now shows its lifetime win rate next to it, labelled Lifetime.",
        ],
    },
    {
        "version": "2026.09.25.547",
        "headline": "Good wallets rows line up",
        "fixed": [
            "On the wide Good wallets list, Track / Open / Remove sat lower than the figures beside them, and spilled into the Good since column. Every figure and the buttons now sit on one line, with room between them, and the reason runs underneath the full width of the row.",
        ],
    },
    {
        "version": "2026.09.25.546",
        "headline": "New good wallets are marked New until you open them",
        "added": [
            "Good wallets: a wallet that joined since you last looked has a blue New badge and a highlighted row. Opening the wallet clears it, everywhere and on every device. The Good wallets figure counts how many are new, and Mark all as seen clears them in one press. Members from before today count as already seen; the last day's joiners start as new.",
        ],
    },
    {
        "version": "2026.09.25.545",
        "headline": "Wallets are checked three at a time",
        "fixed": [
            "With 6,000 pages an hour allowed, wallet checks only reached about 1,900, because the bot read one wallet at a time and waited on every Helius call. Solana wallets are now read three at a time. The hourly limit still applies, and Zerion and Ethereum/Base/BNB reads stay one at a time to protect their daily limits. Set BACKFILL_READERS to change the number (1 restores the old behaviour).",
        ],
    },
    {
        "version": "2026.09.25.544",
        "headline": "A new Helius key is no longer shown as used up",
        "fixed": [
            "After you put new keys into HELIUS_API_KEYS, the status page still said \"max usage reached\" for them. A restart carried over the old keys' used-up marks by position in the list, and nothing retested a key until the keys before it ran out. A used-up mark is now tied to the key that earned it, so a replaced key starts fresh.",
        ],
    },
    {
        "version": "2026.09.25.543",
        "headline": "The status page's wallet-scoring numbers no longer pause the bot",
        "fixed": [
            "The status page worked out its wallet-scoring progress while you waited, pausing the store for up to 6 seconds every couple of minutes. The figures are now counted in the background, and the status page shows the latest one.",
        ],
    },
    {
        "version": "2026.09.25.542",
        "headline": "The last long pause in table counting is gone",
        "fixed": [
            "Before counting a big table, the bot looked up the table's first and last row in a single query. That one query read the entire trades table and paused the store for about 25 seconds. It is now two quick lookups.",
        ],
    },
    {
        "version": "2026.09.25.541",
        "headline": "Counting big tables no longer pauses the bot",
        "fixed": [
            "Counting the largest tables, such as the 1.9 million trades, paused the store for up to 25 seconds, even in the background. Big tables are now counted a slice at a time, so other work runs in between.",
        ],
    },
    {
        "version": "2026.09.25.540",
        "headline": "The status page no longer slows the bot it reports on",
        "fixed": [
            "The bot's status check counted its largest tables each time it was read, after a one-minute cache. Right after a restart that paused everything for up to 24 seconds. The counts now refresh in the background every 10 minutes, and the status page shows the latest one.",
        ],
    },
    {
        "version": "2026.09.25.539",
        "headline": "Opening a wallet page no longer slows the bot",
        "fixed": [
            "Looking up names for the tokens a page showed also kicked off a search of every trade for unnamed tokens, about once a minute while a wallet page was open. That search now runs on its own 15-minute schedule. A page's own tokens are still named within a minute.",
        ],
    },
    {
        "version": "2026.09.25.538",
        "headline": "Fewer long pauses in the background",
        "fixed": [
            "The daily storage check spent up to a minute searching big tables for duplicate rows, and the site waited each time. It now uses indexes, or skips a table whose own rules already rule duplicates out.",
            "Refilling the wallet-check queue from recent scans paused the store for about 8 seconds every 10 minutes. It now has an index for its lookup.",
        ],
    },
    {
        "version": "2026.09.25.537",
        "headline": "Restarts no longer slow the site down",
        "fixed": [
            "Every update restarts the bot, and each restart re-ran the storage check from scratch, pausing the site for up to half a minute. The check's result is now kept, so a restart reuses today's result and the check runs once a day.",
        ],
    },
    {
        "version": "2026.09.25.536",
        "headline": "The site stays responsive right after a restart",
        "fixed": [
            "For about half a minute after every restart, the daily storage check counted every table in one go, and the whole site waited for it. It now counts one table at a time, so pages keep loading while it runs.",
        ],
    },
    {
        "version": "2026.09.25.535",
        "headline": "All wallets opens straight away",
        "fixed": [
            "All wallets rebuilt its whole list every 30 seconds while you waited. It now shows the last list immediately and refreshes it in the background, so only the first load after a restart waits for the full build.",
        ],
    },
    {
        "version": "2026.09.25.534",
        "headline": "All wallets and other heavy pages load faster",
        "fixed": [
            "All wallets could sit on its loading skeleton. One step that reads the tokens each wallet sent out took 18 seconds on the full store, and the whole site waited while it ran. It now has an index of its own and takes a fraction of a second.",
            "The wallet-grouping pass re-ran every few minutes because new trades kept arriving, and each run paused the store for about four seconds. It now runs at most every 15 minutes. A funder you flag still applies straight away.",
        ],
    },
    {
        "version": "2026.09.25.533",
        "headline": "Tokens get their names and market caps again",
        "fixed": [
            "Wallet pages showed many tokens as shortened addresses with empty entry and exit market caps. Token names were only looked up when the wallet-reading queue was empty, which it has not been since the bulk scans began. Names are now looked up on their own schedule, and a wallet's Wins &amp; losses table asks for its own tokens, so they fill in within a minute or two of opening the page.",
        ],
    },
    {
        "version": "2026.09.25.532",
        "headline": "Burned tokens no longer show up as a top holder on Ethereum, Base and BNB scans",
        "fixed": [
            "On EVM chains, tokens sent to a burn address (0x...dEaD or the zero address) were ranked as a normal wallet. On PEPE the burn address came 10th with 1.6%. Burned supply is now left out of the holder list and counted under \"Pooled or burned\", and the quick quote says \"pools, vaults and burns\".",
        ],
    },
    {
        "version": "2026.09.25.531",
        "headline": "One request the CoinGecko demo plan doesn't serve no longer benches every backup key for an hour",
        "fixed": [
            "When GeckoTerminal is rate limited, the bot asks CoinGecko with your backup keys. A single request the demo plan doesn't cover used to switch off every key for an hour, one after another, so GeckoTerminal stayed \"Rate limited\" with nothing to fall back on. Now only a key CoinGecko actually rejects (missing, invalid or on the wrong host) is switched off.",
        ],
    },
    {
        "version": "2026.09.25.530",
        "headline": "A new provider key is tried at once instead of inheriting the old key's \"Refused by plan\"",
        "fixed": [
            "Changing a provider's key (Solscan, Alchemy, Etherscan) no longer leaves its card on \"Refused by plan\" for up to a day. A plan refusal now belongs to the keys that earned it, so after a redeploy with new keys the bot checks the new key right away.",
        ],
    },
    {
        "version": "2026.09.25.529",
        "headline": "A Telegram alert for every Helius key that stops working, saying where to put a new one",
        "added": [
            "Every Helius key now sends a PROVIDER QUOTA alert when it stops working, including each key in HELIUS_API_KEYS. The alert says exactly where the new key goes, for example \"key 2 of HELIUS_API_KEYS\".",
            "A key Helius rejects outright (mistyped, revoked or deleted) is now caught too: its alert says \"refused\", and reads move to the next key.",
            "When every history key is out, the alert starts with \"STOPPED\": no wallet is being checked until one is refilled.",
        ],
    },
    {
        "version": "2026.09.25.528",
        "headline": "Every scanned contract's wallets now get checked, and twice as fast",
        "changed": [
            "A scanned wallet's first check now reads its newest 300 transactions (3 pages) instead of up to 9 pages. Most wallets can be judged from that; the ones that show a profit are read deeper afterwards. Roughly twice as many wallets get judged per hour on the same credits.",
            "New Railway setting BACKFILL_PAGES_PER_KEY (default 120): how many history pages an hour each working Helius key reads. Raise it to check wallets faster, at the cost of using credits faster.",
        ],
        "fixed": [
            "Wallets from bulk scans that were turned away when the reading line was full (\"not queued\") are now added back automatically every 10 minutes as room frees up, newest scans first. Nothing is dropped to make room.",
        ],
    },
    {
        "version": "2026.09.25.527",
        "headline": "Discovery shows which waiting wallets are queued and which were never queued",
        "fixed": [
            "Under each scan's Good count, \"waiting\" is now split into wallets queued for a history read and wallets that were never queued because the reading line was full. The second kind only gets read by a slower background sweep later.",
        ],
    },
    {
        "version": "2026.09.25.526",
        "headline": "More Helius keys now mean faster wallet checks",
        "changed": [
            "Every extra Helius key you add to HELIUS_API_KEYS (comma-separated) now also speeds up reading scanned wallets' history: 120 pages an hour for each key that still has credits, up to 600. Before, extra keys only took over when one ran out, and the speed stayed at 120 whatever you added.",
            "When a key runs out of credits it is skipped and the next one takes over, and the hourly speed drops by that key's share. Live alerts keep their own key and are never used for this.",
            "Health shows how many history keys are working next to the pages-per-hour figure.",
        ],
    },
    {
        "version": "2026.09.25.525",
        "headline": "Discovery says how many of a scan's wallets are still waiting to be judged",
        "fixed": [
            "Previously scanned showed \"Good 0\" for scans whose wallets had not been checked yet, which read as \"no good wallets\". A wallet is judged only after its trading history is read, and on a big batch of scans those reads queue up for hours. The Good column now says \"N waiting\" while nothing is judged, and otherwise \"X of Y judged\" with how many are still waiting.",
        ],
    },
    {
        "version": "2026.09.25.524",
        "headline": "Discovery results: both columns end level, live chart full width underneath",
        "fixed": [
            "A scan's result page no longer leaves an empty block under the left column, whether or not you scroll. The token card and \"What this scan found\" now sit beside the good wallets in two columns of equal height, and the live chart has its own full-width row underneath (it is bigger too). The scrolling side column added in the last update is gone.",
        ],
    },
    {
        "version": "2026.09.25.523",
        "headline": "Discovery: no more empty space beside a scan's results",
        "fixed": [
            "On a scan's result page, the token card and \"What this scan found\" now stay in view beside the good wallets and the live chart as you scroll, instead of ending early and leaving an empty block on the left.",
        ],
    },
    {
        "version": "2026.09.25.522",
        "headline": "The dashboard moves now: pages slide in, numbers count up, charts draw themselves",
        "added": [
            "Motion everywhere: a page's header, figures and cards rise in one after another, headline numbers count up to their value, chart lines draw from left to right, and cards lift when you point at them.",
            "Settings > Display > Motion: Always animate (the default), Follow device, or Reduce. Before this, a Windows setting with animations turned off switched every animation in the dashboard off.",
            "The top bar now shows which section and page you are on.",
        ],
        "changed": [
            "Transitions are slower and smoother.",
            "On wide screens the pages use more of the width instead of leaving empty margins.",
            "Side-by-side cards beside a chart are the same height, so there is no empty gap under the shorter one.",
        ],
    },
    {
        "version": "2026.09.25.521",
        "headline": "Dashboard redesign, part two: new typeface, new sidebar, new page switcher and headline cards",
        "changed": [
            "The whole dashboard now uses the Inter typeface, shipped with the app, instead of the system's default font.",
            "New sidebar: every item has its own icon chip, and the page you are on is a raised row with a solid blue icon.",
            "The tabs above each page (All wallets, Good wallets, Tracked...) are now a rounded switcher, with the open page highlighted.",
            "Headline figures are cards again, each with its own icon and a much larger number, and page titles are bigger and bolder.",
            "Discovery's scan box is larger and leads the page; wallet profiles open with the wallet's name and figure cards on the page itself.",
            "On a phone, the headline cards sit two to a row.",
        ],
    },
    {
        "version": "2026.09.25.520",
        "headline": "Dashboard redesign: calmer, clearer pages in both themes",
        "changed": [
            "Every page's headline figures are now one clean strip instead of a row of separate boxes, so the numbers read together at a glance.",
            "The sidebar and top bar sit on the page background, and the current page is marked with a thin accent line instead of a filled block.",
            "Cards are flatter with lighter borders, and table headings are a simple line instead of a grey band, so the data stands out more.",
            "A wallet's profile now opens with its name and figures on the page itself, with the evidence in cards below.",
            "Tracked wallets shows its figures and the profit-over-time chart as one block.",
            "In lists, a wallet's status is a coloured word with a dot instead of a filled badge, so a list of results no longer reads like a list of alarms.",
            "Each list's four export links are now one Export button with the formats in a menu.",
            "Both the dark and light themes were retuned: a deeper near-black in dark, a softer neutral grey in light.",
        ],
    },
    {
        "version": "2026.09.25.519",
        "headline": "Deploys no longer freeze the site for minutes",
        "fixed": [
            "Every restart re-ran two database jobs that held the store for about four minutes (a duplicate-transfer check over 1.6 million rows and a full statistics refresh), so the website was slow or stuck after each update. The check now runs only until its safeguard exists, and the statistics refresh only after a database change or once a week.",
        ],
        "known": [
            "The first restart after this update still refreshes statistics once; later restarts skip it.",
        ],
    },
    {
        "version": "2026.09.25.518",
        "headline": "The dashboard loads faster on repeat visits, and Health names what makes the site stall",
        "added": [
            "Health now records any database task that holds the store for a second or more, with what it was doing. The site's slow moments come from the server waiting on that one store; this names the cause so it can be fixed.",
        ],
        "changed": [
            "The dashboard's script and style files are now kept by your browser between visits instead of being asked for again on every page load.",
        ],
    },
    {
        "version": "2026.09.25.517",
        "headline": "Tracked Alerts shows what each buy did +1h, +6h and +24h later, counted the same way as the wallet page",
        "added": [
            "Tracked Alerts: each tracked buy now shows its multiple 1 hour, 6 hours and 24 hours after the buy, from the price sample nearest each time. No sample near that time shows a dash, never 1x.",
            "The wallet page's after-the-buy returns gain a +6h figure beside +1h, +4h and +24h.",
        ],
        "changed": [
            "Both pages read these figures through one shared rule (same time window, same nearest sample), so they can no longer disagree about the same buy.",
        ],
        "known": [
            "Buys measured before this release have no +6h figure; it fills in for new buys from now on.",
        ],
    },
    {
        "version": "2026.09.25.516",
        "headline": "Stricter Good wallet promotion (no lottery wallets, scalpers or airdrop dumpers) and a warning for wallets in a cold two weeks",
        "added": [
            "Tracked wallet buy alerts now carry a ⚠️ Cold 14d form line when the wallet closed at least 6 trades in the last 14 days, won under a quarter of them and lost money overall.",
            "A wallet in a cold 14 days is left out of the home group's confluence card (several tracked wallets buying one token). Rooms that track the wallet still get their own cards.",
        ],
        "changed": [
            "Consistent, Proven and Exceptional now also need the wallet to be in profit without its single best token, so one lucky 50x on top of losses no longer qualifies. The roster funnel names this reason.",
            "A wallet whose median hold is under 5 minutes over 8 or more closed trades is marked as a fast scalper and is not promoted to Good Wallets automatically: it trades too fast to copy from an alert.",
            "On a token's top traders, a wallet that sold much more than it bought (an airdrop or tokens sent in) or bought under $50 no longer counts as a winning play or a candidate.",
            "Wallets already on Good Wallets are never removed by these rules. One that no longer meets them shows a warning, as before. Every wallet is re-judged quietly, so no flood of messages.",
        ],
        "fixed": [
            "Tracked Alerts and the Tracked Wallets cards could show an impossible best peak (like 213,371x) for a buy whose market cap could not be trusted, while Tracked Performance hid it. All pages now use the same rule and show why the multiple is missing.",
        ],
    },
    {
        "version": "2026.09.25.515",
        "headline": "Health now shows the history reading capacity and the EVM re-read progress",
        "fixed": [
            "The new history figures (pages an hour, pages read in the last hour, queue limit) and the progress of the one-time Ethereum, Base and BNB re-read were computed but not shown on /health. They are now.",
        ],
    },
    {
        "version": "2026.09.25.514",
        "headline": "Bulk scans protect live alerts, can be cancelled, and flag tokens your Good or tracked wallets hold; duplicate transfers cleaned up",
        "added": [
            "Bulk scan: a Cancel queued scans button on the dashboard and /cancelscan in Telegram stop the waiting contracts of a paste (the one being scanned finishes and is kept).",
            "Bulk scan: as soon as a pasted token's scan finds a Good wallet or a tracked wallet among its holders, a short message names them, in the chat that sent the paste (or the home group for a dashboard paste).",
            "Older Ethereum, Base and BNB wallets found by scans before the October fixes are re-read once in the background, a few at a time, so their records use the corrected readings.",
        ],
        "changed": [
            "Bulk scans and Rescan all now read through your history Helius keys instead of the main key, so a large batch can never use up the credits that keep live tracked-wallet alerts arriving. A single scan you run yourself still uses the main key.",
            "The history reading queue now holds up to 180 wallets, matching the 120 pages an hour the second Helius key allows (it was sized for 40). Health shows the hour's capacity, pages read and the queue limit.",
        ],
        "fixed": [
            "Token transfers with an unknown sender or receiver could be saved twice (203 extra rows). They are merged into one, keeping the earliest, and a new safeguard stops it happening again.",
        ],
    },
    {
        "version": "2026.09.25.513",
        "headline": "Pulse: the \"today\" figures no longer look like they contradict their bars",
        "fixed": [
            "Just after midnight, Pulse showed Events today 0, Wins 0 and Top events 0 beside bars from yesterday evening, with \"last 12 hours\" under each 0, so it looked like nothing had happened in 12 hours. The big figure is still today's count, but each card now gives its bars' own count (for example \"9 in 12h\") and fades the hours from before today.",
        ],
    },
    {
        "version": "2026.09.25.512",
        "headline": "Redesign, part 5: Tracked performance uses the same clean rows as every other list",
        "changed": [
            "Tracked performance lists each wallet as a clean row; an opened wallet is highlighted so its buys read as part of it.",
        ],
    },
    {
        "version": "2026.09.25.511",
        "headline": "Redesign, part 4: one-line filter toolbar on Tokens, quieter warnings on Good wallets, a calmer Settings page",
        "changed": [
            "Tokens: search, chain and sort sit on one toolbar above the list; monitoring, activity and alert-count filters fold into More filters, which opens by itself and shows how many are set.",
            "Good wallets: a lapsed member's warning keeps its \"Under the rule since…\" heading in amber, with the reason in muted text, so the row's figures stay readable.",
            "Settings: the list of things RayTrack never does is folded into one line you can open.",
        ],
    },
    {
        "version": "2026.09.25.510",
        "headline": "Redesign, part 3: the Pulse page you land on is now a live dashboard",
        "changed": [
            "Pulse opens with four figure cards (events today, wins, top events, and when the last event came in), each with the last 12 hours as small bars.",
            "Below them, a wide Activity by hour chart sits beside Busiest tokens, then the live feed beside Best since the alert.",
        ],
    },
    {
        "version": "2026.09.25.509",
        "headline": "Redesign, part 2: system status moves into the sidebar; the top bar is just search, notifications, theme and your account",
        "changed": [
            "On a computer, system health, Live and the Status menu sit together in a small card at the bottom of the sidebar, and the top bar keeps only search, notifications, theme and your account.",
            "On a phone, where the sidebar is a slide-out menu, the health and Live controls stay in the top bar.",
        ],
    },
    {
        "version": "2026.09.25.508",
        "headline": "Redesign, part 1: clean tables, a calmer sidebar and quieter live labels on every page",
        "changed": [
            "Every table and feed (All wallets, Good wallets, Tokens, Wallet Alerts, Tracked, Alpha) now uses clean rows under a light header band instead of a filled box per row.",
            "Wallet and token avatars are round, and names no longer carry a dotted underline.",
            "The sidebar has small capital section labels and shows the page you are on in the accent colour.",
            "The green \"live — updated 2s ago\" pill on every panel is now a small \"Live · 2s\" with a dot. Stale and error warnings stay prominent.",
        ],
    },
    {
        "version": "2026.09.25.507",
        "headline": "Good wallets and Tokens get their own charts; a failed Discovery scan no longer gives a wrong reason",
        "added": [
            "Good wallets shows Win rate by wallet for the selected 30D / 60D / 90D window, on a fixed 0–100% scale, using only wallets with a measured record.",
            "Tokens shows the Biggest 24h moves among the listed tokens, green up and red down, using only tokens whose reading carried a 24h change.",
        ],
        "fixed": [
            "A Discovery scan that was refused (for example with no Helius key) said its top traders were missing because \"this run was recorded before scans walked their top traders\". It now says the holder scan did not run, so nothing was walked.",
        ],
    },
    {
        "version": "2026.09.25.506",
        "headline": "Good wallets says why no win rate is measured yet",
        "fixed": [
            "The median win rate on Good wallets said \"not enough completed trades\" even when the real reason was that RayTrack has only seen the wallets for a few days. It now shows the records' own reason, such as \"seen for 20 days, not 30\".",
        ],
    },
    {
        "version": "2026.09.25.505",
        "headline": "Pages now lead with a chart: alerts over time, your tracked wallets' P&amp;L over time, and the day's activity on Pulse",
        "added": [
            "Wallet Alerts opens with a wide Alerts over time chart beside the breakdown by type; the alert list and signal performance follow.",
            "Tracked wallets shows Realised P&amp;L over time for the wallets in view, under the summary figures. Each wallet counts from the day it started being tracked; a missing day is a gap, never a guess.",
            "Pulse shows Activity by hour for the day beside the feed.",
            "The wallet and token charts get a soft area fill, a value scale and dates at each end.",
        ],
    },
    {
        "version": "2026.09.25.504",
        "headline": "The Signal Scoreboard moves into Wallet Alerts, next to Outcomes",
        "changed": [
            "Signal Scoreboard is now a tab of Wallet Alerts (Wallet · Tracked · Outcomes · Scoreboard · Activity) instead of its own sidebar row, so everything about how good the alerts are sits in one place. Its address and Ctrl+K search are unchanged.",
        ],
    },
    {
        "version": "2026.09.25.503",
        "headline": "A calmer top bar and less clutter above every page",
        "changed": [
            "The top bar now shows only system health and Live. Watches, the database and its speed, the clocks, refresh speed and \"refresh everything now\" moved into one Status menu (the ··· button). A warning such as the Solana feed being down still appears in the bar.",
            "List pages no longer repeat \"Home / Page\" above their tabs and title. The trail and its Back button stay on detail pages, where they help.",
            "Empty lists say \"Checked just now — nothing to show yet\" instead of a technical sentence.",
            "On a phone the top bar fits on one row again.",
        ],
    },
    {
        "version": "2026.09.25.502",
        "headline": "One used-up Helius key no longer stops Recent Checkup, history reads or winner digs while your other keys still work",
        "fixed": [
            "Recent Checkup said \"blocked\" whenever the dedicated history key had used up its credits, even with other Helius keys in HELIUS_API_KEYS ready to read. It now checks every key it can switch to, and only says blocked when all of them are spent.",
            "The same fix for the wallet history status line and for digging the early buyers of 5x winners, which had been skipping every winner since the history key ran dry.",
        ],
    },
    {
        "version": "2026.09.25.501",
        "headline": "The Health page shows exactly what is being served: frontend build, backend release, commit, and whether they match",
        "added": [
            "A Build card on the Health page: the dashboard bundle's own build ID and time, the backend release, the commit Railway deployed and when the process started.",
            "Build compatibility says Verified only when the served dashboard was built from exactly the source deployed beside it; otherwise Mismatch or Unknown, with the reason. It also tells you when your open tab is running an older bundle and needs a reload.",
            "A stale dashboard build now fails the release checks, so a design change can no longer ship in the source without reaching the screen.",
        ],
    },
    {
        "version": "2026.09.25.500",
        "headline": "The Providers page now shows your Helius key pool",
        "fixed": [
            "The Helius row on the Providers page names HELIUS_API_KEYS when it is set and counts every Helius key in use, like the other providers. No key is ever shown.",
        ],
    },
    {
        "version": "2026.09.25.499",
        "headline": "Three new dashboard views: a Signal Scoreboard, a smart-money map on every token, and a trade replay with a follow simulator on every wallet",
        "added": [
            "Signal Scoreboard (Intelligence): how often our alerts reached 2x, 5x and 10x over 7, 30 or 90 days, by alert kind, by buy size and by wallet. Every unmeasured alert is counted with its reason, never as a miss.",
            "Smart-money map on the token page: a bubble per wallet that traded or holds it (good, tracked, dormant), whether it still holds, trimmed or is out, their P&amp;L here and shared funders. Holding is only claimed where the wallet page would claim it.",
            "Trade replay on the wallet page: every buy and sell on the token's own stored chart, and what copying the wallet would have made. Bags with no price count at $0, so the totals are floors and say \"at least\".",
        ],
        "known": [
            "The replay's drawdown is measured at trades only; a fall while holding between trades is not seen, and the card says so.",
        ],
    },
    {
        "version": "2026.09.25.498",
        "headline": "GeckoTerminal rate limits fall back to your CoinGecko keys: prices, charts and candles keep coming when the free host says slow down",
        "added": [
            "When GeckoTerminal's free host refuses (429), the same request goes to CoinGecko's onchain API with COINGECKO_API_KEY, then each key in COINGECKO_API_KEYS, in order.",
            "A key that hits its own limit cools down and the next key takes over; with every key cooling, the free host is asked again, so reads only slow down, never stop.",
            "/health shows the fallback by key slot and env var name (never a key).",
        ],
        "known": [
            "With no CoinGecko key set, behaviour is exactly as before.",
        ],
    },
    {
        "version": "2026.09.25.497",
        "headline": "Watch cards grow with the buy: bigger buys get the wallet's record, signals and a verdict; dormant wallets handled with care; the buyer's address is tap-to-copy",
        "added": [
            "Watch alerts are size-tiered like tracked alerts: from $1k a Wallet box (its record with the win-rate sample, 90-day form, our tracked calls) and a verdict line; from $5k a Signals box too (funder, links, earlier winners).",
            "A dormant wallet's first buy always gets at least the detailed card, whatever its size.",
            "Every watch card ends with the buyer's full address as a tap-to-copy line under the token's CA.",
        ],
        "fixed": [
            "Dormancy the bot cannot verify from thin history now reads \"Dormancy unverified\", never refuted, and a top-up keeps the first card's wording.",
            "A wallet with no assessment says \"not assessed yet\", not \"no record\", since the card shows records beside it.",
            "Past calls count tokens, not rooms, and never the token being alerted.",
        ],
    },
    {
        "version": "2026.09.25.496",
        "headline": "Bigger tracked-wallet cards by buy size, the Pulse live feed, and accurate figures",
        "fixed": [
            "Tracked buy and sell cards show market caps on one supply, compare the follow-up against the buy's own fill, and recognise USD1 and CASH as stablecoins.",
            "ADDED follow-ups count only the wallet's own new buys since the alert, never the same buys twice.",
            "Background jobs that held up the server (old-data cleanup, position rebuilds for very busy wallets and the every-minute wallet passes) now run without blocking it.",
        ],
    },
    {
        "version": "2026.09.25.495",
        "headline": "The watchlist alerts again, fake market caps are gone, and delivered-swap buys count",
        "fixed": [
            "Watched tokens now hear every buy. The watchlist feed only asked Helius for transactions it labels as swaps, which missed about half of pump.fun buys; it now takes unlabelled ones too.",
            "A watch started or stopped from the dashboard now updates the Helius feed straight away; before, it heard nothing until something unrelated updated it. A failed update is retried, and an update that changes nothing costs no Helius credits.",
            "A buy is never sized at $0 because a SOL price read failed. An error while checking a wallet no longer silences it on that token. A genuine first buy is no longer missed when checked within seconds. A wallet that goes quiet and comes back is checked again. Extending a watch never shortens it.",
            "Market caps on watch cards come from the right token. $Dacity showed a child token's cap ($2.8k-$3.5k for a ~$14M token) because a backup lookup took the first search result without checking it. That lookup is gone, an implausible cap is re-read from the other indexes or shown as unavailable, and multiples, win rates and wallet hits are never measured from such a reading. Bad readings already stored are cleaned up at start-up.",
            "A buy paid by one wallet and delivered to another (the $FTR case) is now credited to the wallet that paid, and the card says where the tokens were sent.",
            "The dashboard says what each watch can do. Tokens the engine watches after a tracked wallet buys are labelled \"engine · measures outcomes, no buyer alerts\" instead of looking like alerting watches. The top bar shows one honest alerting count, expired watches stop showing as active, and the Watches page shows the real tracking state.",
        ],
    },
    {
        "version": "2026.09.25.494",
        "headline": "Removing a tracked wallet removes it",
        "fixed": [
            "Removing a wallet from tracking on the dashboard now takes it off that room's list, so it disappears from Tracked Wallets and Tracked performance straight away. Before, it only switched tracking off and the wallet stayed listed as \"tracking off\". Wallets already removed that way are no longer listed either.",
            "Everything recorded about a removed wallet is kept. Good wallets still judges it on its record and now shows it as not tracked.",
        ],
    },
    {
        "version": "2026.09.25.493",
        "headline": "Tracked wallet alerts follow your ticks exactly, and fake multiples are blocked",
        "fixed": [
            "In a wallet's Track settings, a ticked box with an empty field now alerts at every size, a typed number becomes that wallet's minimum, and an unticked box never alerts. No room bar or default sits in between. Wallets tracked with blank boxes will now alert on every buy, sell and exit of 0.1 SOL or more, so type a number in any box where that is too much. Wallets added with /add (boxes never shown) keep their old bars until the settings are saved.",
            "The 45-minute buy cooldown on a token now applies per room, and a buy at least 3x bigger than the card that started it goes through. A small card in one room can no longer silence a big buy in another.",
            "Airdrops worth under $10 never alert, even with the box ticked and empty.",
            "A follow-up card no longer prints a market cap that is smaller than the buy itself, or a multiple measured from it. The \"$5.0k at $3.5k MC ... 3,919x since the alert\" kind of figure now reads \"not measured\".",
        ],
    },
    {
        "version": "2026.09.25.492",
        "headline": "Several keys per provider: when one is refused, the next takes over",
    },
    {
        "version": "2026.09.25.491",
        "headline": "The server stops choking on busy wallets' trades",
        "fixed": [
            "The dashboard and the Telegram bot stopped answering because, for every trade a tracked wallet made, the bot replayed that wallet's whole history in the token, copying the position at every step. It took about 2 seconds per trade on the server's main loop, back to back for busy wallets.",
            "The replay no longer copies anything, and the lookup of a wallet's transfers in one token has its own database index. A wallet with more than 1,000 trades in a token (a volume bot) is no longer replayed live; its trade card just leaves out the before/after bag details.",
        ],
    },
    {
        "version": "2026.09.25.490",
        "headline": "Rolled back .489 while the site was not answering",
        "fixed": [
            "After .489 the website stopped answering entirely. This release puts the code back exactly as it was in .488 while the cause is found.",
        ],
    },
    {
        "version": "2026.09.25.488",
        "headline": "Health now shows where the server got stuck",
        "fixed": [
            "When the server stops answering, the health page now records where it was stuck: which line, for how long, and when. The slowdown can then be traced to its cause instead of guessed at. It records only code locations, never any data.",
        ],
    },
    {
        "version": "2026.09.25.487",
        "headline": "The dashboard opens again: Tracked performance no longer stalls the server",
        "fixed": [
            "The website was very slow on every page, then would not open at all (the health check took up to four minutes). Tracked performance re-read, re-named and re-grouped every tracked wallet's buys on each page refresh, ran part of that work inside the server's main loop, and retried a failed build on every worker cycle. Every other page waited behind it.",
            "The table is now built once in the background (every 4 hours or on Refresh) and each page load just shows it. Token names are filled in by a separate background pass every 10 minutes. A failed build waits 10 minutes before trying again.",
            "Token-name lookups use the database index instead of scanning the whole alerts table, and each wallet's newest 100 buys are cut in the database instead of reading all of them first.",
        ],
    },
    {
        "version": "2026.09.25.486",
        "headline": "Tracked performance names its tokens instead of showing addresses",
        "fixed": [
            "Some buys on Tracked performance showed a bare address like 6k6mkc4U…pump instead of the token's name, because the buy itself carried no name. The page now names every token the bot has seen a name for anywhere (alerts, scans, watches, token records). Any still unnamed are queued for the bot's background naming pass and show their name on a later load.",
        ],
    },
    {
        "version": "2026.09.25.485",
        "headline": "Tracked performance lists every tracked wallet, and no impossible multiples",
        "fixed": [
            "Tracked performance showed only three wallets: it read the newest 300 buys overall, and one busy wallet had 255 of them. It now lists every wallet you track, each with its own newest 100 buys, and wallets with no buys yet are listed as \"no buys yet\".",
            "\"Best peak 213371x $SAPLING\" came from a buy whose own price implied a market cap of a few dollars, a dust-priced or mis-sized trade. When a buy's price implies a market cap under $1,000, no multiple is claimed from it, on this page or in the 2x / 3x replies. The note says why.",
        ],
        "known": [
            "EVM wallets are listed but show no buys: tracked EVM wallets alert, but their buys are not followed for outcomes yet.",
        ],
    },
    {
        "version": "2026.09.25.484",
        "headline": "Helius key pool: add more keys, and when one runs out the next takes over",
        "added": [
            "Set HELIUS_API_KEYS in Railway to more Helius keys, separated by commas. Every read (alert lookups, scans, wallet history, top-trader walks) starts on its usual key; when Helius says a key has used up its credits, the same request is asked again on the next key, and later calls skip the used-up key without trying it.",
            "/health lists each pool key by number (never its value) and how many keys can still read. A used-up key is only a blocker when every key is used up.",
        ],
        "known": [
            "The live webhook stays on HELIUS_API_KEY, because it is registered to that one account.",
            "Wallet-history reads never fall back onto HELIUS_API_KEY: its credits keep alerts arriving. They use HELIUS_BACKFILL_API_KEY, then the pool.",
        ],
    },
    {
        "version": "2026.09.25.483",
        "headline": "/dormantlist has pages: arrows to every wallet, not \"and 12 more\"",
        "fixed": [
            "/dormantlist showed the first nine wallets and \"and 12 more\" with no way to reach them. It now pages: every wallet is on a page, ◀ 1 / 3 ▶ arrows sit under the card, numbering carries across pages, and Refresh stays on the page you are reading.",
            "The pager is shared, so any list card that runs past one message uses the same arrows.",
        ],
    },
    {
        "version": "2026.09.25.482",
        "headline": "Bulk scan: paste any number of contracts, scanned one by one in the background",
        "added": [
            "Paste two or more contract addresses in Telegram, or use /scan with several, and RayTrack queues them all as one bulk scan. They are scanned one at a time in the background with a pause between each. You get ONE status card, edited as it goes (\"Scanning 4 of 12\") and once when it finishes, with the notable wallets recorded, top traders ranked, new wallet candidates and one line per token. Admins only.",
            "On the Discovery page, a Bulk scan box under the scan form: paste addresses one per line, comma- or space-separated, or inside DexScreener, Birdeye, pump.fun or explorer links. It counts them as you paste. Pick Both, Notable holders or Top traders, then press Scan all. The job card shows which token is being scanned and how many notable wallets have been saved so far.",
            "Every scan in a batch saves what a single scan saves: notable wallets, top traders, plays and wallet candidates.",
        ],
        "known": [
            "One address works exactly as before: a pasted one is offered to watch, and /scan of one is the normal scan card.",
            "Duplicates are scanned once. Contracts already queued, being scanned, or scanned in the last 15 minutes are skipped and counted, unless \"rescan fresh ones too\" is ticked. Top traders alone works on Solana only.",
            "A DexScreener link usually carries the pair's address, not the token's, so that scan reports it is not a token.",
        ],
    },
    {
        "version": "2026.09.25.481",
        "headline": "Discovery's live chart skips the pump.fun bonding curve once a coin has graduated",
        "fixed": [
            "The chart could show a coin's pump.fun bonding curve instead of its live pool. GeckoTerminal lists the curve as a pool, and just after graduation it can still have the most 24-hour volume. Launchpad curves (pump.fun, Raydium Launchlab, Meteora's bonding curves, Moonshot) are now skipped whenever the coin has another pool. A coin still on its curve still shows the curve.",
        ],
    },
    {
        "version": "2026.09.25.480",
        "headline": "Discovery's live chart picks a pool that has a chart",
        "fixed": [
            "A Twin chart read \"No data here\". The chart used DexScreener's deepest pair, which was Twin against the PUMP token on PumpSwap, and GeckoTerminal draws no candles for that pool. The chart now takes the busiest pool from GeckoTerminal's own list, so it always picks one GeckoTerminal charts. DexScreener's pairs are only the fallback, with SOL and stablecoin pairs first.",
        ],
    },
    {
        "version": "2026.09.25.479",
        "headline": "Tracked buy cards no longer print a wrong \"now\" market cap or uPnL",
        "fixed": [
            "A tracked $USC buy on Raydium Launchlab read \"MC $26.2k · now $9.7k\" and \"uPnL −$157\" on a $250 buy made that minute. The market reading came from another pool, not from the market moving.",
            "On a live card, when the market price is more than 2x away from the wallet's own fill, the card shows the market cap at the fill and prints neither \"now\" nor a uPnL from that reading.",
        ],
        "known": [
            "A late card (a catch-up sent minutes or hours after the buy) still shows \"now\", because the market may really have moved by then.",
        ],
    },
    {
        "version": "2026.09.25.478",
        "headline": "Tracked performance: remove a wallet from tracking, asked first",
        "added": [
            "Each wallet on Tracked performance has a Remove wallet button under its buys. It opens a popup listing the groups the wallet is tracked in; press one to stop tracking it there, or Cancel.",
        ],
        "known": [
            "Removing stops its alerts in that group. The buys already on this page stay.",
        ],
    },
    {
        "version": "2026.09.25.477",
        "headline": "Tracked performance: each wallet judged on its alerts, its buys one click away",
        "changed": [
            "Tracked performance is now one row per tracked wallet: its alerts, how many reached 2x, the median and best peak, the median now, its realised P&amp;L, and a verdict on its alerts: performing, mixed, not performing, or too few alerts to judge.",
            "Click a wallet to open its buys underneath: market cap at the buy and now, the peak, and what it did with each bag.",
            "Sort wallets by best on alerts, most alerts, or newest alert. The nickname is no longer printed twice.",
        ],
        "known": [
            "The verdict counts only alerts whose buy was priced, and needs at least 3. Performing: 40% or more of its alerts reached 2x, or its median peak is 2x or more. Mixed: from 20% with a 1.3x median. Peaks are sampled, so they are at least that high.",
        ],
    },
    {
        "version": "2026.09.25.476",
        "headline": "New Wallets tab: Tracked performance, every tracked buy and how it did",
        "added": [
            "A Tracked performance tab beside Tracked lists every tracked wallet's buy with what its token did since: the market cap at the buy and now, the multiple now and at its peak, and what the wallet did (holding, sold part, or exited, with realised P&amp;L).",
            "Four figures lead the page: tracked buys, still holding, how many reached 2x, and the best peak. Sort by newest buy, best peak or best now.",
            "The table rebuilds every 4 hours and re-reads the market for coins nobody sampled in that time. Refresh rebuilds it now, once every 5 minutes.",
        ],
        "known": [
            "It shows the newest 300 tracked buys. The multiples are the 2x / 3x replies' own figures, counted from the market at the buy. An entry whose buy was never priced shows a dash, never 0x.",
        ],
    },
    {
        "version": "2026.09.25.475",
        "headline": "Rescan all: every top trader it walks now gets read and judged",
        "fixed": [
            "Rescan all already walked each Solana contract's top 30 traders as well as its notable holders. But those traders waited in a history-read line of 300 wallets, sized for the old read speed. 68 contracts are about 2,000 traders, so each walk's traders pushed the previous walk's unread ones out, and most were never judged.",
            "The line now matches the read speed: 900 with the second Helius key. A Rescan-all walk also waits until the line has room for its whole list of traders, so none of them is pushed out.",
        ],
        "known": [
            "The job takes longer: walks wait for room while the line drains at about 120 pages an hour. Ethereum, Base and BNB contracts are rescanned for holders only; top-trader walks are Solana-only.",
        ],
    },
    {
        "version": "2026.09.25.474",
        "headline": "Discovery: a live chart of the coin fills the empty right side of a scan's result",
        "changed": [
            "The space under \"Good wallets from this play\" now holds a live chart of the coin: its market cap in 15-minute candles from GeckoTerminal, updating as it trades, with a link to the full chart. The column now ends level with the token and count cards."
        ],
        "known": [
            "Your browser loads the chart and finds the coin's deepest pool, so it costs the bot nothing. If that lookup fails, the panel says so; Robinhood Chain coins get no chart."
        ],
    },
    {
        "version": "2026.09.25.473",
        "headline": "/dormantlist redesigned: what the sleepers did, then one box per wallet",
        "changed": [
            "The card opens with a summary of what the dormant buyers did: how many woke up and how much they bought in total, how many slept over a year or a month, how many moved within the hour before buying, how many bought again, and, of the positions read, how many still hold.",
            "Each wallet is its own box: the sleep and the buy size, when it was last active and when it bought, what it did (moved before buying, buys since), its position when read, then the address to copy.",
            "The repeated \"silent for ... last active ...\" sentence is gone. It said the row again with a second clock that disagreed by minutes.",
        ],
        "known": [
            "Holding and sold-out counts are over the positions read only, and the card says how many that is.",
        ],
    },
    {
        "version": "2026.09.25.472",
        "headline": "A wallet that bought below the market no longer gets a fake \"5x since buy\"",
        "fixed": [
            "$BaoBao got a \"5x SINCE BUY\" reply when the token never went 5x. The wallet swapped at a $5.2k market cap through a thin route while the market was at $25.3k that same minute, and it sold back at 0.9x six seconds later. Its fill price was compared with market readings, so it was \"5x\" before the token moved at all.",
            "When the market reading nearest a buy is more than 1.5x the wallet's own fill, multiples now count from that market price: the token's real move since the buy. Rungs already stamped from the fill are taken back.",
        ],
        "known": [
            "Only a market reading from before the buy, or within two minutes after it, can replace the fill. A reading later than that counts as the token's real move, so a genuine fast pump still gets its 2x / 3x reply.",
            "The $BaoBao 5x reply that was already sent cannot be withdrawn.",
        ],
    },
    {
        "version": "2026.09.25.471",
        "headline": "Run check now's answer no longer squeezes the All wallets title",
        "fixed": [
            "After pressing Run check now, its answer was one long line in the page header and squeezed the title to \"All / wal / let / s\". The answer now wraps under the button.",
        ],
        "known": [
            "The press queues nothing while the history queue is full; it says so. With the new history key the queue drains about three times faster, and later presses queue the rest.",
        ],
    },
    {
        "version": "2026.09.25.470",
        "headline": "The win-rate column fills in: what RayTrack has read, else GMGN's 30 days, always labelled",
        "fixed": [
            "A scan's Win rate column was a dash for most wallets, even when the Record column beside it showed 65W / 62L. Most scan wallets have only part of their history read, and a full 30D / 60D / 90D window will not answer from a shorter read. The column now shows what that read showed, with its length: 62% · 41d means 62% of closed positions won over the 41 days RayTrack has read.",
            "A wallet with no closed position read yet now shows GMGN's own 30-day win rate, labelled GMGN 30D, instead of a dash.",
            "Telegram's notable-wallet list prints the same figures, for example 60d 58% (41d read).",
        ],
        "known": [
            "A wallet whose history is still being read, and that GMGN has no figure for, still shows a dash. It is never shown as 0%.",
            "The full-window figure, the Good list and the roster rule are unchanged. The shorter-read figure is display only.",
        ],
    },
    {
        "version": "2026.09.25.469",
        "headline": "Notable wallets show their 30D / 60D / 90D win rate",
        "added": [
            "On a scan's notable wallets (Whales, Rich, Dormants, Freshies and All top wallets) the dashboard now has a <b>Win rate</b> column: 30D in large type with 60D and 90D beneath, so you can see at a glance whether a wallet is worth watching. The full reason for each window is on hover.",
            "The Telegram list of notable wallets (the button under /scan) adds the same line to each wallet: win rate 30d · 60d · 90d.",
        ],
        "known": [
            "A win rate needs closed positions RayTrack has read. A wallet whose history is not read yet shows a dash (or \"no closed position measured yet\"), never 0%.",
        ],
    },
    {
        "version": "2026.09.25.468",
        "headline": "Top traders say how much of the token they read, and can read it all",
        "added": [
            "<b>Read the full history</b> on a partial walk: one deeper read of the token at the same pool, with its Helius cost shown before you press. It is refused while the Helius allowance is used up, and if it is cut short it says so and can be asked again.",
        ],
        "fixed": [
            "When the top-traders walk read only part of a token's history, every page and card now says so (for example \"most profitable in 1,000 of at least 10,000 transactions\") instead of calling them the token's top 30. A partial rank is never printed as the token's rank.",
            "Tiny positions (under $100) are counted but never ranked as top traders, and a walk now also reads the token's launch, where the biggest early traders usually are.",
        ],
    },
    {
        "version": "2026.09.25.467",
        "headline": "Tokens are no longer duplicated across chains",
        "fixed": [
            "Ethereum and Base tokens were sometimes saved under Solana too (CUBE showed twice, ASTEROID too), splitting their alerts and history. Every place that saves a token now takes its chain from a real reading, and an 0x address is never filed under Solana.",
            "On startup, existing duplicates are merged into the token's real chain, using only what RayTrack already has on record (never a guess). Anything it cannot settle is left in place and counted on the health page.",
            "An Ethereum /scan is recorded as Ethereum, not Base.",
        ],
    },
    {
        "version": "2026.09.25.466",
        "headline": "Discovery no longer jumps to the top when you pick a category",
        "fixed": [
            "Picking a holder category (Whales, Rich, Dormants, Freshies), a scope or a sort on a scan's results keeps the page where it is and keeps the list open, instead of jumping back up to the scan box.",
        ],
    },
    {
        "version": "2026.09.25.465",
        "headline": "Tracked wallets redesigned as a portfolio",
        "changed": [
            "Tracked wallets opens with four figures (realised P&amp;L, open value, wallets active in 24h, DCA adds this week), each saying what it covers.",
            "Each wallet is one large card: where it alerts, its realised P&amp;L, open value and last trade, its largest open positions and its newest buys and sells. A side list of every wallet in view jumps to its card and stays in place as you scroll.",
        ],
    },
    {
        "version": "2026.09.25.464",
        "headline": "Command Centre and the system pages in the new design",
        "changed": [
            "The Command Centre keeps its panels where they were but each is a calmer card: large figures on the top row, a jump bar for the common actions, live alerts as clean rows, and quieter provider, activity and alpha panels.",
            "Health and Providers lead with a verdict card, then one card per provider. Scan History is a clean table of scans, and Settings is grouped into calm cards.",
        ],
    },
    {
        "version": "2026.09.25.463",
        "headline": "Alpha and the alert pages redesigned: status first, then a calm feed",
        "changed": [
            "Wallet Alerts, Tracked Alerts and Alpha open with large status tiles (for example all alerts, positive, negative and unmeasured, each with its share), then filters as labelled fields, then the feed.",
            "Each event reads as one calm row: what happened in colour, the wallet and token, the size, where it was delivered, and the outcome. A side panel breaks the alerts down by type.",
            "An alert's own page leads with a clear outcome card and a chart.",
        ],
    },
    {
        "version": "2026.09.25.462",
        "headline": "Discovery redesigned as a scanning workspace",
        "changed": [
            "Discovery opens with the scan itself: one card with the chain, the contract, what to find (notable holders, top traders or both) and the Scan button, all visible at once.",
            "While a scan or a Rescan runs, a progress card shows a thick progress bar with the percentage, when it started, the ETA once it can be estimated, and complete / partial / failed / waiting counts, with any provider problem in plain words.",
            "The latest result shows the token beside the Good wallets it produced (why each qualified, Track / Open), and scan history is a clear compact table with the contract, when, counts, status and Rescan.",
        ],
        "fixed": [
            "The tracking panel on a token's page names each room instead of showing \"chat\" and a number.",
        ],
    },
    {
        "version": "2026.09.25.461",
        "headline": "The room list shows every group, by name",
        "fixed": [
            "The room picker (for starting a watch from a token's page) now lists every group: the home / Godfather group by its name instead of a number, the extra tracking group that was missing, and the other groups the bot is in. Configured rooms come first. Direct messages are no longer offered as rooms.",
        ],
    },
    {
        "version": "2026.09.25.460",
        "headline": "The wallet page redesigned: one hero card, then performance beside the reasons",
        "changed": [
            "A wallet's page opens with one large card: who it is, its verdict, four big figures (realised P&amp;L, win rate, completed positions across tokens, evidence), why it matters, and Track wallet / Run recent checkup.",
            "Below it, the main column shows realised P&amp;L over time and the record for each window, then wins and losses; the side column shows why it qualified, how it was found and the Recent checkup. Everything else stays folded in Full analysis.",
        ],
    },
    {
        "version": "2026.09.25.459",
        "headline": "Tokens redesigned: the token list is the workspace",
        "changed": [
            "Tokens opens with three figures only (watching now, alerting in 24h, stale readings), then the list itself.",
            "Every token row says plainly whether RayTrack is watching it, whether its reading is current or stale (and since when), its price with the 24h change, market cap, liquidity, and its last alert with how many in 24h. A figure that was never read is a quiet dash, never an invented number.",
            "Filters are labelled fields (search, sort, chain, monitoring, activity, alerts). On a phone every token is a card.",
        ],
    },
    {
        "version": "2026.09.25.458",
        "headline": "All wallets redesigned: verdict tiles over one calm workspace",
        "changed": [
            "All wallets opens with four tiles: Good, Not good, Not judged yet and Removed by you, each with its share of the list. Each tile is also the filter for it.",
            "Filters are labelled fields in one row (chain, how it was found, type, sort), and every wallet is a row card: avatar and name, how it was found, its verdict, recent activity, performance, and Track / Open.",
            "On a phone every wallet is a stacked card.",
        ],
    },
    {
        "version": "2026.09.25.457",
        "headline": "Good wallets redesigned: figures first, every wallet a decision card",
        "changed": [
            "Good wallets opens with four figures: how many good wallets (and how they were found), how many you do not track yet, how many are under the rule, and the median win rate for the window you picked (only from wallets actually measured).",
            "Each wallet is a card: its avatar and name, chain and traits, the win rate for the selected window in large type with the other two windows beneath, realised P&amp;L, trades and tokens, consistency, last trade, and Track / Open / Remove. Click a card to see every other figure and the full reason.",
            "Recent changes and the wallets you removed sit side by side under the list. On a phone each wallet is a stacked card with the decision figures first.",
        ],
    },
    {
        "version": "2026.09.25.456",
        "headline": "A new look for the whole dashboard: bigger type, calmer surfaces, a cleaner shell",
        "changed": [
            "Every page has larger headings and figures, labels in plain sentence case instead of tiny capitals, more space, and large rounded cards separated by surface colour instead of lines.",
            "A cleaner sidebar and top bar: a wide search, one calm status cluster (every signal kept), and round buttons for refresh, alerts, theme and the admin menu.",
            "Light mode is its own design: white cards on a soft grey-blue background with gentle shadows. Dark mode is near-black with layered surfaces.",
        ],
    },
    {
        "version": "2026.09.25.455",
        "headline": "Discovery and the system pages: the last visual fixes",
        "fixed": [
            "On a phone, a scan's candidate cards show Open, a menu and Compare instead of eleven buttons, and nothing pushes the page sideways.",
            "While a chain cannot scan right now (for example Helius not set up or its allowance used up), its Rescan buttons are greyed with the reason said once; Rescan all and Retry only send contracts that can run, and the chain picker starts on a chain that can scan.",
            "Problems are worded plainly (\"Helius not set up\"), the wallet check reads as one short sentence, and a token with no market reading shows a quiet dash instead of a warning on every row.",
            "Discovery uses the shared page header, state boxes and progress bar like the rest of the dashboard.",
        ],
    },
    {
        "version": "2026.09.25.454",
        "headline": "Alert pages: clearer pages, outcomes and charts",
        "fixed": [
            "Wallet Alerts and Tracked Alerts page through only what was actually read, with the pager at the foot of long lists too; a failed read is said once with one Retry.",
            "Alert types read as words everywhere (including the Command Centre). Only the time checkpoints that are really measured are offered, the signal chart has a legend and a scale, and the outcome of an alert says which kind of empty it is when nothing is measured yet.",
            "A postmortem only judges an alert once its 24-hour reading is in. Totals are never added up over unpriced positions; open value says \"at least\".",
        ],
    },
    {
        "version": "2026.09.25.453",
        "headline": "Wallet pages: no more contradictions between figures",
        "fixed": [
            "A wallet's wins and losses list every round trip, so it never says \"no loss\" beside \"8 lost\". The 30-day win rate is the same number everywhere on the page.",
            "A wallet you removed from Good wallets says \"removed by you\", never \"not good\". A Good wallet whose record is not on the page no longer claims \"proven\" beside \"nothing measured\".",
            "Wallets no longer meeting the Good rule lead with why, not with the praise from when they joined. Recent changes says \"first verdict\" for a wallet judged for the first time.",
            "When a wallet's history cannot be read right now, the page says so once instead of promising a read that will not happen. The checkup panel says \"not checked\" once, with the reason first.",
            "On a phone, All wallets and Good wallets show the columns you decide on first.",
        ],
    },
    {
        "version": "2026.09.25.452",
        "headline": "Smoother tabs, charts and dialogs; easier-to-read Light mode",
        "changed": [
            "Switching tabs or segments fades the new content in, charts ease to new data instead of jumping, and every dialog, drawer and panel opens and closes the same smooth way. Buttons, chips and rows give the same quick feedback on hover, focus and press.",
            "Light mode text and labels were darkened where they were hard to read against pale backgrounds.",
            "Nothing animates when your system is set to reduce motion, and no animation delays a page from opening.",
        ],
    },
    {
        "version": "2026.09.25.451",
        "headline": "Health and Providers lead with the answer; every monitor page shares the header",
        "changed": [
            "<b>Health</b> and <b>Providers</b> now open with the conclusion (for example \"Every part of the system is working\" or \"2 providers refusing\"), with each provider's details folded underneath. A used-up Helius allowance is counted in that conclusion.",
            "Tokens, Scan History, Watches, Watchboard, Activity, Signal Outcomes, API usage, Coverage, Settings and the other system pages share the same header and the same loading, empty and error states. A figure that has not loaded yet is never shown as 0.",
        ],
    },
    {
        "version": "2026.09.25.450",
        "headline": "One page header and clear loading, empty and error states across the wallet pages",
        "changed": [
            "Every wallet and alert page now opens the same way: its title, one line saying what the page is for (more on hover), one live indicator, and the main action beside it.",
            "When something cannot be shown, the page says which case it is: still loading, nothing found (and what was checked), only partly loaded, out of date (and when it last updated), a provider refusing (which one and what to do), or not enough evidence yet. Technical details are folded away instead of shown as the message.",
            "Summary figures use one tile style: the figure, what it is, and what it covers.",
        ],
    },
    {
        "version": "2026.09.25.449",
        "headline": "Discovery keeps your saved results and says plainly what went wrong",
        "changed": [
            "<b>Discovery</b> is one workspace, in the order you use it: scan a contract, the scan's live progress (contracts done, time, holders and traders found, complete / partial / failed), the latest result, what needs attention, and every contract scanned before.",
            "Every problem is one plain sentence: what happened, what was kept, and what to do (for example: Helius rate-limited the scan, saved results are kept, it retries after the cooldown). Technical details are folded away. While the Helius allowance is used up, Rescan on Solana says so instead of failing out of sight.",
        ],
        "fixed": [
            "A newer scan that failed or came back empty because a provider refused never replaces a contract's last good result. The saved result stays, with the failed try shown beside it.",
            "Unreadable provider answers, cut-short holder pages and results that could not be saved are reported as such, never as a complete scan.",
        ],
    },
    {
        "version": "2026.09.25.448",
        "headline": "Alpha and the alert pages say what happened, why it matters and whether it was delivered",
        "changed": [
            "Every event on <b>Alpha</b>, <b>Wallet Alerts</b> and <b>Tracked Alerts</b> now reads in one order: what happened, the wallet and token, why it matters in one line, and where it was delivered (or why it was not).",
            "When a card could not be delivered, the row says what to do, in plain words (for example: the bot is no longer in this room, add it back). Only actions that exist are offered.",
            "Each page opens with count tiles (by kind, delivered or not); every tile is a filter, and its number is what it lists. On a phone every event is a readable card.",
        ],
    },
    {
        "version": "2026.09.25.447",
        "headline": "Tracked wallets is a positions and P&amp;L workspace",
        "changed": [
            "<b>Tracked wallets</b> opens with summary figures (realised P&amp;L, unrealised P&amp;L only when every open bag is priced, open value, active in 24h, DCA adds), each saying what it covers.",
            "Each wallet is a card with its current positions (size, cost, value, P&amp;L %), its recent buys, sells, DCA and position changes, a 30-day sparkline, where it alerts, and links to its alerts and its page.",
            "\"Sold all\" appears only when the ledger closed the position; a wallet whose record could not be read says so instead of showing nothing.",
        ],
    },
    {
        "version": "2026.09.25.446",
        "headline": "The wallet page opens with one summary card",
        "changed": [
            "A wallet's page now starts with one card: the wallet, its chain and style, ONE verdict, four key figures (realised P&amp;L, win rate with its window, completed positions across tokens, evidence quality), why it matters in one sentence, and two buttons: Track wallet and Run recent checkup. Figures RayTrack has not measured are left out, never shown as 0.",
            "The Recent checkup panel leads with what changed since the last check, says in one plain sentence what it could not read, and keeps technical details folded away.",
        ],
    },
    {
        "version": "2026.09.25.445",
        "headline": "All wallets and Good wallets: the useful columns first",
        "changed": [
            "<b>All wallets</b> now shows six columns by default: the wallet, how it was found (holder, top trader, from watches, tracked), its verdict, recent activity, its realised P&amp;L with win rate, and Track / Open. Everything else is one click away in Columns.",
            "A figure RayTrack could not read is left blank with the reason on hover, instead of \"not read\" repeated down a column.",
            "The Verdict filter shows its counts, and every filter's counts now match what it lists.",
            "Both pages open with a one-line purpose; Good wallets leads with its roster figures (good, not tracked yet, no longer meeting the rule).",
        ],
    },
    {
        "version": "2026.09.25.444",
        "headline": "Faster dashboard pages",
        "changed": [
            "Large dashboard pages (a wallet's page, Good wallets, All wallets, "
            "Tracked) now download 6 to 14 times less data, which matters most "
            "on a phone connection.",
        ],
    },
    {
        "version": "2026.09.25.443",
        "headline": "Recent Checkup on every wallet page",
        "added": [
            "A <b>Recent checkup</b> button on a wallet's page reads only what is "
            "new since its last checkup and shows a short summary: trades, "
            "realised P&amp;L change, positions opened / added / reduced / closed, "
            "and how its 7D / 30D / 90D form moved.",
            "It says exactly what it could not read (a provider refusing, the hourly "
            "page budget, a stretch it did not reach), keeps its place for the next "
            "checkup, and never adds or removes a wallet from Good Wallets.",
        ],
    },
    {
        "version": "2026.09.25.442",
        "headline": "Scrollbars are always visible",
        "changed": [
            "The page's scrollbar and every table's scrollbar are now always shown, "
            "greyed out when everything already fits, so you can always see whether "
            "there is more. Tables with a Columns button (like Good wallets) also "
            "always show their ‹ › arrows.",
        ],
    },
    {
        "version": "2026.09.25.441",
        "headline": "Discovery: Rescan all, live progress, and honest scan results",
        "added": [
            "<b>Rescan all</b> on Discovery runs as one job that survives a reload "
            "or a restart, with live progress, Cancel and Retry. Pressing it twice "
            "never queues anything twice, and contracts whose every scan failed "
            "are included.",
            "Every scan now says how it ended: complete, partial, provider "
            "refused or rate-limited, timed out, Helius allowance or key, bad "
            "address, unsupported chain, no holders, or an internal error. The "
            "Helius notice appears only when Helius really refused.",
        ],
        "fixed": [
            "A Base or Ethereum explorer refusing a request is retried later, "
            "never filed as an invalid address, and a busy provider holds only "
            "its own chain back for a while instead of failing every contract.",
            "<b>Top 30 / Top 100 traders</b> means exactly that many different "
            "wallets, taken in turn by total P&amp;L, realised P&amp;L and return "
            "(profitable entries only).",
        ],
    },
    {
        "version": "2026.09.25.440",
        "headline": "The Columns list no longer covers the table",
        "fixed": [
            "The <b>Columns</b> list now opens as a panel at the right of the window "
            "and the page makes room for it, so a column you tick appears straight "
            "away and nothing is hidden under the list. A wide table scrolls "
            "sideways as usual; Esc or a click elsewhere closes the panel.",
        ],
    },
    {
        "version": "2026.09.25.439",
        "headline": "Tables scroll while the Columns list is open",
        "fixed": [
            "With the <b>Columns</b> list open you could not scroll the table (or the "
            "page) to see the columns you had just added. Now the table scrolls "
            "normally underneath it; a click elsewhere or Esc closes the list.",
            "On Good Wallets an added column now appears before Track / Open / "
            "Remove, which stay the last column.",
        ],
    },
    {
        "version": "2026.09.25.438",
        "headline": "Good Wallets is a permanent roster: only you remove a wallet",
        "changed": [
            "A wallet on <b>Good Wallets stays there</b>. If its record weakens it "
            "keeps its place with a warning (\"no longer meets the rule since …\"), "
            "and the Home group is no longer told it was demoted.",
            "<b>Remove</b> (on the list and on the wallet's page) asks first, names "
            "the wallet and takes an optional note. A removed wallet is never added "
            "back automatically; <b>Add back</b> is under \"Removed by you\".",
            "The Good table's win rate follows the <b>30D / 60D / 90D</b> selector "
            "(value and sort), with the other two windows under it.",
            "Top traders is now a filter in All wallets (holders · top traders · "
            "from watches · tracked) instead of its own tab.",
        ],
    },
    {
        "version": "2026.09.25.437",
        "headline": "The dashboard has a Light theme",
        "added": [
            "A <b>Light / Dark</b> toggle in the top bar. Your choice is remembered; "
            "until you pick one, the dashboard follows your system setting.",
            "Both themes use the same colours for the same meaning (green is profit, "
            "red is loss), checked for readable contrast, and animations stay off "
            "when your system asks for reduced motion.",
        ],
    },
    {
        "version": "2026.09.25.436",
        "headline": "Tracked wallets go back on the webhook as soon as Helius works again",
        "fixed": [
            "After the Helius key was replaced, the tracked wallets stayed off the "
            "webhook: the sync had been refused while the old key was used up, and "
            "nothing tried again until the next deploy. Now a failed sync is retried "
            "every 10 minutes, and the key coming back re-syncs at once.",
        ],
    },
    {
        "version": "2026.09.25.435",
        "headline": "More wallets: winners' top traders, and deep reads for the most promising",
        "added": [
            "When a watched token runs 5x or more, RayTrack now takes its <b>top traders "
            "by P&amp;L</b> as well as its first buyers, in the same walk, and judges "
            "them like every other wallet.",
            "Wallets that are <b>close to qualifying</b> (some evidence, positive so "
            "far, or on Worth watching) get their full history read first. A scan "
            "you run always goes ahead of them.",
        ],
        "known": [
            "These need Helius. While the Helius allowance is used up, they wait "
            "and resume when a key with credits is set.",
        ],
    },
    {
        "version": "2026.09.25.434",
        "headline": "Linked wallets: only real wallets link wallets together",
        "changed": [
            "Every funder that links wallets is now classified as a <b>real wallet</b>, "
            "an <b>airdrop / mass distributor</b>, an <b>exchange</b> or a <b>program</b>. "
            "Only real wallets link wallets; the others are shown and marked "
            "\"not counted\". A wallet that created its own fleet still links it.",
            "Every existing group is re-derived under this rule in the background, so "
            "groups built through airdrop senders or exchanges disappear.",
            "The wallet page shows each shared funder, what it is, how many wallets "
            "it funded (at least), and whether it counts as a link. Your /flag labels count.",
        ],
    },
    {
        "version": "2026.09.25.433",
        "headline": "The wallet page is one concise screen",
        "changed": [
            "<b>One header</b>: name, verdict, follow word, last seen, and Track / "
            "Copy / Explorer with everything else in one ••• menu. \"Found because\" "
            "is one line.",
            "<b>One strip of measured figures</b> (realised, P&amp;L, win rate "
            "30D/60D/90D, profit factor, expectancy, trades, best-trade share, "
            "median hold) and one line saying how complete the history is.",
            "<b>Open positions</b> lists only positions with a stored price; the "
            "rest are one line. <b>Wins &amp; losses</b> is the top 5 each, without "
            "the columns that kept saying \"fetching\".",
            "Charts, forward returns and trade quality are in one collapsed "
            "<b>Full analysis</b>, and blocks with nothing measured are left out.",
        ],
    },
    {
        "version": "2026.09.25.432",
        "headline": "When the Helius allowance runs out, RayTrack pauses and says so",
        "fixed": [
            "Helius answering \"max usage reached\" is now treated as a used-up "
            "allowance: calls pause for an hour and one test call checks again, "
            "instead of thousands of refused retries.",
            "The Health page shows a banner while it lasts, and the Home group gets "
            "one notice when it runs out and one when it recovers, naming the "
            "Railway setting to change (HELIUS_API_KEY / HELIUS_BACKFILL_API_KEY).",
            "Wallets waiting for a history read stay queued with the reason; they "
            "are never marked as failed or as having no trades.",
        ],
    },
    {
        "version": "2026.09.25.431",
        "headline": "A rules change now applies to every wallet within minutes",
        "fixed": [
            "After the good-wallet rules changed, wallets were re-checked 150 every "
            "ten minutes, so Good wallets showed the old count for hours. A rules "
            "change is now applied to every wallet in a pass or two (it only "
            "re-reads stored trades), still without a burst of Home-group cards.",
        ],
    },
    {
        "version": "2026.09.25.430",
        "headline": "Good wallets: proven dormants count, and a fairer bar for memecoin win rates",
        "changed": [
            "<b>Good / Proven Dormants:</b> a quiet or dormant wallet whose whole "
            "record passes the consistent bar is now good. It used to be excluded "
            "for having no trades in the last 90 days.",
            "A wallet needs <b>40%</b> of its tokens profitable (45% for proven), "
            "down from 50% (55%). The one-trade and one-token caps, the profit "
            "factor and every veto are unchanged, so lucky one-hit wallets stay out.",
            "Measured on today's wallets this takes Good from 2 to about 7. Every "
            "verdict is re-checked quietly over the next few hours, with no burst "
            "of Home-group cards.",
            "The <b>Dormant</b> page's Good / Proven side now matches Good wallets, "
            "and a good wallet that leaves while quiet is reported as demoted, "
            "with its reason.",
        ],
    },
    {
        "version": "2026.09.25.429",
        "headline": "Measuring why so few wallets qualify as good",
        "changed": [
            "RayTrack now measures, once a day, which Good-wallet rule each judged "
            "wallet fails and how many would pass under possible rule changes "
            "(counts only, on /health). The rules themselves are unchanged in "
            "this release.",
            "Chain tabs on wallet lists show only chains that work AND have wallets "
            "in the list; with every good wallet on Solana there is no tab strip.",
        ],
    },
    {
        "version": "2026.09.25.428",
        "headline": "Simpler wallet pages: good wallets only, everything visible, no clutter",
        "changed": [
            "<b>Top traders</b> lists only the good wallets found among a scanned "
            "token's top traders: the token, P&amp;L $ and % on it, win rate, Track. "
            "The walk form, plays filters and walk lists are gone.",
            "<b>Good wallets</b> is one list divided into Top traders, Notable "
            "holders and Other. Every column is visible and each wallet shows its "
            "own 30D · 60D · 90D win rate; no Order, window or Tracked toggles, no "
            "\"how wallets get checked\" panel.",
            "<b>Discovery</b> scans both by default and leads with the play's good "
            "wallets; everything else is behind \"Show every wallet from this scan\".",
            "Chain tabs show only the chains that actually work for that page.",
            "Top traders are now found by P&amp;L $ and by P&amp;L % (with a minimum "
            "size, so dust trades cannot fill the list).",
        ],
    },
    {
        "version": "2026.09.25.427",
        "headline": "Tracked wallet alerts rewritten: what happened, in one plain sentence",
        "changed": [
            "<b>Tracked buys and sells</b> now read like a sentence: \"🟢 BUY $X on "
            "PumpSwap\", then \"mitchalt swapped 2.98 SOL ($318) for 23.3M $X @ "
            "$0.0000136\", what it holds and its uPnL, and the market cap.",
            "Sells say <b>SELL 99%</b> or <b>SOLD ALL</b> (no more \"TRIM −$21\"), "
            "then the realised profit or loss and how long it was held.",
            "One quality word on the wallet line (no separate \"Do not follow\" "
            "line), a links line (DS · GMGN · PH · BE · Tx · Dashboard) and the CA "
            "to copy. A late card says \"⏱ 5h 53m late\" and nothing else.",
            "The venue and price per token appear only when the transaction carries them.",
        ],
    },
    {
        "version": "2026.09.25.426",
        "headline": "Dashboard redesign: one consistent look, tables that scroll properly",
        "changed": [
            "<b>One visual system</b> across the dashboard: calmer panels, one accent "
            "colour, readable labels, one style each for buttons, tags, pop-ups and "
            "loading or empty states.",
            "<b>Tables</b> scroll inside their own box with a visible scrollbar, keep "
            "the wallet column pinned, show \"N more columns\" with arrows, and wrap "
            "long text instead of stretching the page.",
            "Score explanations and the row ••• menu are no longer cut off inside tables.",
        ],
    },
    {
        "version": "2026.09.25.425",
        "headline": "Good-wallet updates: promoted, demoted and gone quiet, told apart",
        "changed": [
            "The <b>Good Wallets</b> update in the Home group separates promoted 🟢, "
            "demoted 🔴 and gone quiet 💤 wallets, and counts newly judged ones 👁️.",
            "A promoted wallet shows where it was found (\"via /scan $BONK\", "
            "\"#3 trader on $WIF\") and its win rate; a demoted one gives its reason "
            "in plain words.",
            "A good wallet that stopped trading is \"gone quiet\", not a removal: it "
            "keeps its record and is never deleted.",
            "Newly judged wallets are one count line, naming at most three worth "
            "watching — never one card per wallet, never repeated.",
        ],
    },
    {
        "version": "2026.09.25.424",
        "headline": "Confluence counts only what wallets kept; Tracked Wallet Performance shows buy size and DCA",
        "changed": [
            "<b>Confluence</b> counts only what each wallet kept: a buy mostly sold "
            "back inside the window no longer counts or pads the combined size.",
            "The same confluence is not announced again for about 4 hours; more "
            "independent wallets joining still escalates at once "
            "(/set confluence_cooldown_min).",
            "<b>Distribution</b> warnings ignore a wallet that only trimmed a small "
            "part of its bag. Both cards add a 💡 line saying why it matters.",
            "<b>Tracked Wallet Performance</b> shows how much was bought per "
            "position (\"at least\" when some buys were unpriced), DCA adds with "
            "their dollar amounts, and when the figures were last built.",
        ],
    },
    {
        "version": "2026.09.25.423",
        "headline": "Track a wallet: airdrops and token mints, and nicknames everywhere at once",
        "added": [
            "<b>Track</b> now offers <b>Airdrops received</b> and <b>Token mints</b> "
            "(off by default). Each is valued at RayTrack's last stored price under "
            "24 hours old, never as proceeds, and alerts only above its own bar "
            "($500 by default; /set min_airdrop_usd, /set min_mint_usd, or per "
            "wallet in the Track form).",
            "New cards: 🪂 AIRDROP ≈$X and ✨ MINTED ≈$X. Spam airdrops with no "
            "recent price send nothing.",
        ],
        "changed": [
            "A nickname typed in the Track form shows on every wallet row straight "
            "away. The Track form says why a category cannot alert when it cannot.",
            "<b>Tracked Alerts</b> has a Received chip for airdrop and mint cards.",
        ],
    },
    {
        "version": "2026.09.25.422",
        "headline": "Wallet pages show only the chains they really support",
        "changed": [
            "Each Wallets page offers only the chains its feature works on. "
            "Unsupported chains are hidden and named in a small \"not offered "
            "here\" note; hover it for the reason.",
            "A chain whose feature is built but has no provider key set stays "
            "visible with a dashed tab that names the key that would turn it on.",
            "<b>Discovery</b> no longer lists BNB and Robinhood as greyed options; "
            "it names them under the form with the reason.",
        ],
    },
    {
        "version": "2026.09.25.421",
        "headline": "Dormant wallets are kept for good, with their full history",
        "changed": [
            "<b>Dormant</b> has two named lists, <b>Good / Proven Dormants</b> and "
            "<b>Bad / Unproven Dormants</b>, covering every wallet RayTrack has ever "
            "called dormant — from alerts, scans, watches or the quality engine.",
            "<b>A dormant wallet is never deleted</b>, good or bad: retention, "
            "candidate and plays pruning, cleanup and the scan queue all leave it alone.",
            "<b>Full history</b>: dormant wallets are read past the one-year limit, "
            "paced by the provider allowance. Each one says how far back the read "
            "got, what is missing and how many trades could not be priced; "
            "\"whole history\" only when the read reached its first transaction.",
        ],
        "known": [
            "Trades from years ago are often unpriced (price history goes back "
            "about a year), so their cost and P&amp;L stay unknown, never $0. Deep "
            "reads on Base and BNB are slow on free provider plans.",
        ],
    },
    {
        "version": "2026.09.25.420",
        "headline": "Scan modes: notable holders, top traders, or both",
        "added": [
            "<b>/scan CA notable</b> (holders only), <b>/scan CA traders</b> (top "
            "traders only) and <b>/scan CA both</b>. Plain <b>/scan CA</b> works as "
            "before: the holder card, with its top traders read in the background.",
            "<b>Top 30 traders</b> by default, <b>top 100</b> when the token's current "
            "market cap is verified above $50M. FDV, a stale or a missing reading "
            "keeps it at 30, and the scan says why. 100 candidates is never 100 "
            "good wallets: exchanges and routers are left out.",
            "<b>Discovery</b> has a Find control for the same three modes.",
        ],
        "changed": [
            "A scan's wallet check says what really happened: good wallets found "
            "(and why), still pending, not enough history, or none from holders / "
            "from traders / from either. An unread wallet is never called bad.",
            "<b>All wallets</b> shows why each verdict passed or failed, when "
            "RayTrack first and last saw the wallet, and every scan that found it.",
        ],
    },
    {
        "version": "2026.09.25.419",
        "headline": "Good wallets is the curated roster, with a 30D / 60D / 90D win rate",
        "changed": [
            "<b>Good wallets</b> lists only wallets that pass the quality rules. "
            "Promising ones are on their own <b>Worth watching</b> page under "
            "Wallets → More, beside Dormant, Freshies and Whales.",
            "<b>Win rate 30D / 60D / 90D</b>: the switch recalculates each wallet's "
            "win rate from its completed trades in that period. A thin record says "
            "\"insufficient data\" and a quiet period says \"not measured\" — never 0%.",
            "<b>The table</b> opens on what decides a track: wallet, chain, why it "
            "qualified, win rate, completed trades and tokens, realised P&amp;L, "
            "consistency, behaviour, characteristics, data confidence, recent "
            "activity and Track. The rest is under Columns; the wallet column stays "
            "pinned while the table scrolls sideways.",
        ],
    },
    {
        "version": "2026.09.25.418",
        "headline": "Dashboard: Live Tokens removed",
        "removed": [
            "<b>Live Tokens</b> is gone from the sidebar and the Tokens tabs; it "
            "was left over from the DEX Radar. Every token it listed is on the "
            "<b>Watchboard</b>, and old links go there.",
        ],
    },
    {
        "version": "2026.09.25.417",
        "headline": "Every card checked against what the bot really sends: fuller, and no number under the wrong name",
        "fixed": [
            "<b>Tracked buys</b> show liquidity beside the entry MC, and an ADD "
            "shows what the wallet held before. An unnamed token shows its short "
            "address, never a made-up ticker.",
            "<b>Follow-ups</b> size a USDC-paid buy in dollars (it read "
            "\"+&lt;$1 on 0.002 SOL\"), and <b>2x/3x replies</b> say \"its first "
            "buy\" when there were several buys.",
            "<b>Tracking updates</b> call a wallet a whale only beside its worth, "
            "and say \"at least\" when part of a buy was unpriced.",
            "<b>Top-ups on Base</b> link to Base, not Solana, and show the wallet's worth.",
            "<b>/scan, /price, /holders, /watchlist</b>: the holder count says when "
            "it is a floor, the scan diff fires again, and a stale MC says how old it is.",
            "<b>/walletcheck</b>: a failed read says it failed instead of showing 0, "
            "and an empty or unpriced wallet reads \"Worth unknown\", not $0.",
            "<b>Volume and coordinated-buy signals</b> say how long it held and "
            "when it was found. <b>Ops cards</b> say why a repair failed.",
        ],
    },
    {
        "version": "2026.09.25.416",
        "headline": "Wallet wins and losses: entry and exit that agree with the ROI, fewer empty cells",
        "fixed": [
            "<b>Entry and Exit market cap</b> on the wins/losses table are now "
            "averages on one supply, so Exit ÷ Entry matches the ROI beside it "
            "— no more a 17x move next to +7%.",
            "<b>The peak</b> is never below a price the wallet actually traded at.",
        ],
        "changed": [
            "<b>Entry timing, MFE 24h and Capture</b> are filled from stored "
            "price candles for backfilled wallets, instead of a dash on every row. "
            "A cell still says why when no candle covers it.",
        ],
    },
    {
        "version": "2026.09.25.415",
        "headline": "Every card on the new design: commands, scans, help, ops, market signals",
        "fixed": [
            "<b>1h and 24h updates</b> no longer show a \"Position\" figure that "
            "contradicted what the wallet added. They show the alert's own buy "
            "and market cap, what the wallet did since, and the market cap now.",
        ],
        "changed": [
            "<b>/scan, /price, /holders, /walletcheck, /watchlist, /settings "
            "and /help</b> use the same boxed layout as the alerts.",
            "<b>Ops cards, volume and coordinated-buy signals, announcements "
            "and the welcome pages</b> are on it too.",
            "Two boxes in a row keep a line between them, so they don't read "
            "as one long box.",
        ],
    },
    {
        "version": "2026.09.25.414",
        "headline": "Cards look finished: no gaps around boxes, fuller 1h/24h updates",
        "changed": [
            "<b>No more holes</b> above and below the box on every card — "
            "Telegram already spaces a quote box, so the extra blank lines are gone.",
            "<b>The 1h and 24h updates</b> say who it is (Whale, Dormant wallet), "
            "the position now against the alert, buys/sells since, and the "
            "market cap now with its move — plus a Chart link.",
        ],
    },
    {
        "version": "2026.09.25.413",
        "headline": "New card design for updates: 1h/24h updates, tracking updates, 2x/3x replies, good-wallet changes",
        "changed": [
            "<b>The 1h and 24h updates</b> lead with what happened -- ADDED, SOLD, "
            "EXITED, HOLDING -- then the token's move since the alert and the "
            "position in one box; no signal score.",
            "<b>Tracking updates</b> say how many trades and the net in one "
            "line, list at most three wallets with their full addresses, and "
            "keep Edit / Pause / Stop.",
            "<b>2x/3x replies</b> and the <b>good-wallets update</b> are on the "
            "same design.",
        ],
    },
    {
        "version": "2026.09.25.412",
        "headline": "New card design for tracked wallets' sells, exits, moves and confluence",
        "changed": [
            "<b>Take profit, trim, full exit and sell cards</b> use the new "
            "layout: the event and what it made lead, then who, then the "
            "numbers in one box (sold share, cost, multiple, held for, market "
            "cap at entry and at the sale), the contract tap-to-copy, links "
            "last. The room and DYOR are one quiet line at the foot -- no "
            "more pinned header.",
            "<b>Moved out, tracked confluence and distribution, and tracked "
            "follow-ups</b> are on the same design.",
        ],
        "notes": [
            "The 1h/24h updates, tracking updates and the remaining cards "
            "follow in the next release.",
        ],
    },
    {
        "version": "2026.09.25.411",
        "headline": "New card design, starting with buy alerts",
        "changed": [
            "<b>Buy alerts have a new layout.</b> The event and size lead "
            "(🟢 BUY $4.2k · $TICKER), then who bought, then the "
            "one reason it fired; the numbers sit in one box (market cap, "
            "liquidity, worth, record); the contract is tap-to-copy; links "
            "last. Copy wallet / Copy CA buttons, and one tracking button "
            "that shows this group's state.",
            "This covers watch alerts (first buy and top-up) and tracked "
            "wallets' buys. Sells, follow-ups, updates and the other cards "
            "move to the same design next.",
        ],
    },
    {
        "version": "2026.09.25.410",
        "headline": "Good wallets: a Worth watching list, Top traders back, Run check now",
        "added": [
            "<b>Good wallets shows two tiers:</b> Good (the strict list the "
            "home group hears about) and <b>Worth watching</b> -- wallets with a "
            "measured record and a positive realised P&amp;L that are not "
            "vetoed. Each row says why, with Track on every row.",
            "<b>Top traders is back</b> in the Wallets tabs: every scan's top "
            "30 traders, ranked by total P&amp;L.",
            "<b>Run check now</b> queues the notable wallets whose history was "
            "never read -- scan holders of every category, /watch-alert "
            "wallets and top traders -- and re-judges wallets on the spot. "
            "Once every 10 minutes.",
            "<b>How wallets get checked</b>: a panel saying what runs after "
            "each scan, the automatic re-check, how fast history is read, and "
            "live status.",
            "<b>All wallets lists the wallets your /watch alerts found</b> "
            "(\"From watches\"), beside scan holders and traders.",
        ],
    },
    {
        "version": "2026.09.25.409",
        "headline": "Tracking can go to the new wallets group; the phantom Home 2 is gone",
        "changed": [
            "<b>\"Alerts go to\" offers the Home (Godfather) group and the new "
            "tracking group</b> (-5362269758), named by its Telegram title once "
            "the bot has seen it. The \"Home 2\" entry, which was not a real "
            "group, is no longer offered.",
        ],
    },
    {
        "version": "2026.09.25.408",
        "headline": "Scans are no longer empty: the list opens the holder scan, and the top 30 traders fill",
        "fixed": [
            "<b>Previously scanned showed every coin as empty.</b> Each scan also "
            "starts a top-30-traders walk, which saves its own run a moment "
            "later; the list showed that walk (no holders, \"not ranked\", "
            "\"2 scans\") instead of the holder scan. The list and Open now go "
            "to the holder scan, and walks are not counted as scans.",
            "<b>A walk's page said \"68 holders read\"</b> when those were "
            "traders. It now says it is the traders walk of its scan, links "
            "back, and lists its traders.",
        ],
        "changed": [
            "<b>Top 30 traders are ranked by total P&amp;L</b> -- realised plus "
            "unrealised at the coin's recent price -- so a wallet still holding "
            "a winner counts, not only the ones that already sold. Wallets that "
            "sold at a profit are always kept. Realised and unrealised are "
            "shown apart everywhere, with the price the open bag was valued "
            "at; a wallet whose cost is unknown is counted, never ranked at $0, "
            "and tokens it sent away are never counted as held.",
        ],
        "notes": [
            "Press Open on a coin scanned before this release to see its "
            "holder scan; rescan it for traders ranked the new way.",
        ],
    },
    {
        "version": "2026.09.25.407",
        "headline": "A tracked wallet's exits and take-profits now reach the group that tracks it",
        "fixed": [
            "<b>Exits, take-profits and trims were missing from the groups.</b> "
            "They showed on the dashboard and nowhere else. Two causes: about "
            "half of pump.fun trades are not labelled \"swap\" by Helius, and "
            "the bot only listened for swaps, so those sells (and buys) never "
            "reached the alerts; and exit cards only went to lists that take "
            "sell alerts. Tracked wallets now stream every kind of trade, and "
            "position updates go wherever the wallet is tracked.",
        ],
        "changed": [
            "<b>Position updates are replies under the buy card:</b> "
            "\U0001F6AA FULL EXIT, \U0001F4B0 TOOK PROFIT, \u2702\uFE0F TRIMMED, "
            "\U0001F4E4 MOVED OUT -- with what it made on what it cost, how long "
            "it was held and the market cap then and now. A group that got the "
            "buy card always hears how that position ends, whatever the size; "
            "without the buy card, a standalone card when it is big enough.",
            "If a sell still slips past the live feed, RayTrack re-reads each "
            "tracked wallet's newest history every 3 hours and sends the same "
            "card for a sale up to 6 hours old -- once.",
        ],
        "notes": [
            "Untick \"Take profit / exit\" in a wallet's tracking settings to "
            "stop these for that wallet.",
        ],
    },
    {
        "version": "2026.09.25.406",
        "headline": "Wallets made simple: scan, all wallets, checked, good wallets",
        "changed": [
            "<b>Wallets is three tabs: All wallets, Good wallets, Tracked.</b> "
            "Dormant, fresh, whale and rich are filters on All wallets now, "
            "not separate pages. The P&amp;L leaderboard and Candidates are under "
            "More; the other pages are tucked away, and old links and Ctrl+K "
            "still open them.",
            "<b>After every scan (Telegram or website) its wallets are checked "
            "straight away.</b> The top 50 holders worth keeping and the top 30 "
            "traders go to the front of the history-reading line, newest scan "
            "first, and each wallet is judged the moment its history is read. "
            "The scan's page shows the check: found, read, waiting, good.",
            "<b>All wallets says Good, Not good or Not judged yet</b> for every "
            "wallet, and why one is not judged yet. Good wallets lists the ones "
            "that pass the one rule, with a \"not tracked yet\" filter and "
            "Track on every row.",
        ],
        "removed": [
            "A wallet no longer becomes a candidate just for holding three "
            "scanned coins; it has to show a record. Code nothing used was "
            "deleted.",
        ],
        "notes": [
            "Checking a scan's wallets fully takes a few hours on the shared "
            "Helius key: about 13 first reads an hour.",
        ],
    },
    {
        "version": "2026.09.25.405",
        "headline": "Tracked wallets: follow-ups as replies, a Tracked tab on the dashboard, short cards",
        "added": [
            "<b>What happens after a tracked wallet buys.</b> The room that got "
            "the buy card now gets replies under it: 2x, 3x, 5x, 10x and up "
            "since the wallet's buy; when it takes profit, trims at a loss or "
            "exits (with the share sold and what it made); and when it moves "
            "the tokens to another address. Lists made before this release "
            "get these automatically; a sell-free list never gets sell cards.",
            "<b>Alerts → Tracked</b> on the dashboard: every tracked-wallet "
            "card by category (buys, adds, sells, take profit, exits, "
            "transfers, multiples), the room it went to, or why it was not "
            "sent. Each row opens the wallet and the token; pick a wallet to "
            "see its performance over time and every position it opened.",
            "<b>A daily performance record for every tracked wallet</b>, kept "
            "from today, plus what became of each position: peak, rungs "
            "reached, sold or still holding.",
        ],
        "changed": [
            "<b>Every alert card is short:</b> what happened, the market, one "
            "fact about the wallet, one reason, the buyer and the CA (tap to "
            "copy), links. The long Details section is gone; that detail is "
            "on the wallet's dashboard page.",
            "<b>Copy wallet / Copy CA buttons</b> on tracked-wallet cards, and "
            "a Dashboard button when the bot knows its address.",
            "A sell is no longer dropped because the coin alerted in the last "
            "45 minutes; a wallet selling in chunks is told once per 10 "
            "minutes, and a full exit always goes.",
        ],
        "fixed": [
            "A sell more than a week after the buy said \"opened before "
            "tracking\", and a buy paid in USDC showed the whole sale as "
            "profit. Sell cards now read RayTrack's own record of the position.",
        ],
        "notes": [
            "Cards are recorded from this release on; earlier tracked cards "
            "were never stored, so the Tracked tab starts empty.",
            "Transfer alerts need a second Helius webhook; if the Helius plan "
            "refuses it, the \"Tokens moved out\" option is simply not offered.",
        ],
    },
    {
        "version": "2026.09.25.404",
        "headline": "The good-wallet list was stuck at one wallet; it updates again",
        "fixed": [
            "<b>Good wallets stopped updating.</b> Rechecking wallets went "
            "through every Solana wallet before any Ethereum or Base one, "
            "and stopped at 600, so 373 wallets checked under older rules "
            "were never rechecked. While they waited, the good list stayed "
            "in its silent rebuild with one wallet on it. They are now "
            "rechecked first, whatever their chain.",
        ],
        "notes": [
            "The list rebuilds silently within about half an hour. After "
            "that, wallets joining or leaving it are posted in the home group "
            "at most once an hour.",
        ],
    },
    {
        "version": "2026.09.25.403",
        "headline": "Wallet alerts in the home group: full cards, reply threads, copy buttons",
        "fixed": [
            "<b>The home group's copy of a wallet alert is now the full card.</b> "
            "\"[REPEAT BUYING]\" with a size, \"whale, arb\" and a plain "
            "address is gone. You get the same card the watching room gets: "
            "what happened (\"Topped up $11.0k at $1.2M entry MC — buy 3\"), "
            "the badges, the market, and the details one tap away.",
            "<b>A repeat buy replies to the card about that wallet's first "
            "buy.</b> Any other card about a coin replies to the last one "
            "about it, so one coin reads as one thread. Watching rooms get "
            "the same reply on a top-up.",
            "<b>Every wallet alert has 📋 Copy wallet and 📋 Copy CA "
            "buttons.</b>",
            "A room that watches the coin no longer gets the home copy on "
            "top of its own card for the same buy.",
        ],
    },
    {
        "version": "2026.09.25.402",
        "headline": "Your tracked wallets and inbox candidates get their history read first",
        "changed": [
            "<b>History reads now go in a strict order:</b> wallets you track, "
            "then candidates waiting in the dashboard inbox, then wallets a "
            "/scan or Discovery run found (holders and top 30 traders), and "
            "only then the counterparties seen in passing. A wallet you track "
            "or that reaches the inbox after it was queued moves to the front "
            "straight away.",
        ],
        "fixed": [
            "<b>The queue was taking turns instead of keeping order.</b> The "
            "hour's history pages run out within minutes, and each waiting "
            "read had its own retry timer, so the next free pages went to "
            "whichever timer ran out first. They now wait together, and the "
            "most important read goes first.",
            "<b>132 wallets had dropped out of the queue for good</b> after "
            "being told \"too many requests\" five times. A busy key is not "
            "an unreadable wallet: they now wait (up to an hour at a time) "
            "and try again, and are back in line.",
        ],
        "notes": [
            "Same speed as before: 40 history pages an hour on the shared "
            "Helius key. This changes which wallets are read first, not how "
            "many. /health shows the line by kind under "
            "providers → backfill → waiting_by_tier.",
        ],
    },
    {
        "version": "2026.09.25.401",
        "headline": "Market cap and prices fixed for coins whose biggest pool is against a stablecoin",
        "fixed": [
            "<b>$BORDR showed a $49M market cap; it is about $1.6M.</b> Its "
            "deepest pool pairs it the other way round (JupUSD/BORDR), and the "
            "price index answered with JupUSD's $0.97 price and $62.7M market "
            "cap. Every holder was valued ~600x high, so all 50 read as whales. "
            "Prices now come only from pools where the coin itself is the one "
            "being priced.",
        ],
        "notes": [
            "Scans of a coin like this before this release kept the wrong "
            "figures. Run Discovery or /scan again to replace them.",
        ],
    },
    {
        "version": "2026.09.25.400",
        "headline": "Every scan now also reads the token's top 30 traders, and the home group hears which wallets turned good",
        "added": [
            "<b>/scan and dashboard Discovery now check both sides of a token</b>: "
            "its top holders, as before, AND its top 30 historical traders, "
            "read in the background so the scan reply is not slowed. A token "
            "read in the last half hour is not read again, and the reads run "
            "one at a time.",
            "<b>All of them land in one place</b>, each marked as found as a "
            "holder, a trader, or both. Dashboard → Wallets → Top wallets from "
            "Discovery has a <b>Found as</b> filter; a scanned token's page "
            "shows its top traders beside its holders; From Plays says which "
            "scan asked for each read.",
            "<b>A GOOD WALLETS UPDATE in this group</b>: once an hour at most, "
            "one message naming the wallets that joined the good list (a "
            "consistent or proven record that does not read DO NOT FOLLOW) "
            "and the ones that dropped off, with what changed and why. The "
            "dashboard's Wallets page lists the same changes.",
        ],
        "notes": [
            "The first build of the good list is quiet: every wallet is still "
            "being re-scored under the new rules, and announcing that would "
            "list every good wallet at once. Updates start after it. A "
            "Solana scan now spends up to 20 more Helius calls.",
        ],
    },
    {
        "version": "2026.09.25.399",
        "headline": "Every column of a big table is reachable, and each wallet says where it was found",
        "fixed": [
            "<b>Long tables now scroll inside their own box</b>, left-right and "
            "up-down, with the column names pinned on top and the wallet "
            "pinned on the left — so the columns on the right of Top Traders "
            "are always reachable. ◀ ▶ ▲ ▼ buttons above each table jump "
            "sideways or to the first and last row, and say how many columns "
            "are still to the right.",
        ],
        "added": [
            "<b>Found from</b> on Top Traders, right after the wallet: the /scan "
            "or Discovery run, the top-traders walk or the winner it was early "
            "in (with its rank and return there), or the alert that first "
            "named it. Hover for the full list; it is in the Excel export too.",
        ],
    },
    {
        "version": "2026.09.25.398",
        "headline": "A token sent away is counted once, even when it was stored twice",
        "fixed": [
            "<b>The new storage check found 61 duplicated token transfers</b> — "
            "ones with no recorded counterparty were saved again each time "
            "they arrived. A wallet's bag is now taken down once per send, "
            "never twice, whatever the store holds.",
        ],
    },
    {
        "version": "2026.09.25.397",
        "headline": "Track wallets in one step, name them everywhere, and hear when your wallets move together",
        "added": [
            "<b>Tracked wallets moving together are now one alert.</b> When 2 "
            "or more of your tracked wallets put real money into the same "
            "coin within an hour, you get ONE <b>TRACKED CONFLUENCE</b> card: "
            "each wallet, what it spent, the combined total, the time window "
            "and why it matters. Wallets that share a funder count once. A "
            "new card only comes when more wallets join, never for every "
            "top-up.",
            "<b>A warning when 3 or more tracked wallets sell the same coin</b> "
            "together: one <b>TRACKED DISTRIBUTION</b> card with what each sold "
            "and how much of its bag.",
            "<b>Nicknames, everywhere.</b> Name a wallet once — with the pencil "
            "on the dashboard or <code>/nick &lt;wallet&gt; &lt;name&gt;</code> — "
            "and that name shows on every alert, /scan, /toptraders, every "
            "dashboard list and every export.",
            "<b>Track from the dashboard in one step.</b> The Track button opens "
            "a small window: nickname, which alerts you want (important buys, "
            "important sells, a new position, heavy buying in a row, a large "
            "position change), the dollar size each needs, and the room — "
            "Home or Godfather only. /add uses the same tracking.",
            "<b>Tracked Wallet Performance</b> on the dashboard: every tracked "
            "wallet with its open positions, recent buys and sells, repeat "
            "buying, realised and unrealised P&amp;L and when it last traded.",
            "<b>Top Traders from Plays</b>: wallets found because they did well "
            "on a specific coin, and the ones that keep doing it across "
            "several. Strong ones go to Candidates for you to judge.",
            "<b>Every wallet now says FOLLOW, WATCH or DO NOT FOLLOW</b>, and "
            "its lifetime record separately from its recent form — a proven "
            "wallet in a bad quarter reads exactly that. A new top level, "
            "EXCEPTIONAL, sits above NOTABLE.",
        ],
        "fixed": [
            "<b>The wallets section is simpler.</b> Tabs are now Overview, Top "
            "Traders, From Plays, Dormant, Freshies, Whales, Watchers, "
            "Compare and Tracked; the technical pages moved under More. The "
            "overview shows who is good, why, and on how much evidence, "
            "instead of internal counters.",
            "<b>Wide tables keep the wallet column in view</b> while you "
            "scroll sideways, and say when there are more columns. Every "
            "wallet list exports to Excel in full, nickname included.",
            "<b>Money alerts are sized in dollars.</b> A buy paid in USDC used "
            "to count as $0 towards a group alert.",
            "<b>The dashboard opens faster</b>: each page loads on its own "
            "instead of all forty at once.",
        ],
        "notes": [
            "Every wallet is re-assessed once under the new rules over the "
            "next few hours. Room settings changed with the group alert: "
            "<code>cluster_min_usd</code> replaces <code>cluster_min_sol</code>; "
            "/settings lists the dollar sizes for each alert type.",
        ],
    },
    {
        "version": "2026.09.25.396",
        "headline": "No more candidate cards here — they are reviewed on the dashboard now",
        "fixed": [
            "<b>The candidate cards were spam, and they are gone.</b> Every "
            "ten minutes the bot posted a card for every wallet it was "
            "thinking about, assessed or not. Nothing about a candidate is "
            "sent to Telegram any more. Trade alerts are unchanged.",
        ],
        "added": [
            "<b>Dashboard → Candidates now opens with an inbox</b>: every "
            "wallet the bot found early in winning coins, which winners and "
            "how early, its record, and two buttons — <b>+ Track</b> adds "
            "it to your tracked wallets here, <b>Reject</b> takes it out of "
            "the list. Qualified, Tracked and Rejected each have a tab.",
        ],
        "notes": [
            "A tracked candidate starts with alerts off, like /add — turn "
            "them on from /trackedwallets. Rejected candidates are cleared "
            "after 14 days.",
        ],
    },
    {
        "version": "2026.09.25.395",
        "headline": "Wallets that keep finding winners now ask to be tracked",
        "added": [
            "<b>A wallet early in three different winners in 30 days</b>, "
            "whose record is MEASURED or better, now arrives here as a card: "
            "the winners it found, how early it was in each, its record and "
            "realised profit — and a <b>➕ Track Wallet</b> button.",
            "<b>One press adds it to your list here with tracking on</b>, "
            "the same as /add, and alerts are yours to switch on from the "
            "card that comes back. Nothing is tracked without a press.",
            "<b>A candidate whose record has not been read yet</b> has its "
            "history moved up the queue first, so the card can say what it "
            "has actually done rather than just that it was early.",
        ],
        "notes": [
            "Candidates that go 14 days without another winner are cleared "
            "out. What was recorded about each winner's early buyers stays, "
            "so one that comes back is picked up again.",
        ],
    },
    {
        "version": "2026.09.25.394",
        "headline": "Winning coins now bring in new wallets on their own",
        "added": [
            "<b>When a watched coin reaches 5x</b> — on a real pool, $25K+ "
            "liquidity and a $100K+ market cap — RayTrack now reads its "
            "launch and records its first 50 buyers. This was the one step "
            "of the wallet loop that was built and never switched on.",
            "<b>A buyer who was early in another winner too becomes a "
            "candidate wallet</b>, and its history is queued to be read. "
            "Being first once is not enough — somebody is always first.",
            "<b>It is gentle on the data key:</b> one coin at a time, at "
            "most 31 calls each, paced to two a second, and each coin is "
            "dug once. /health shows what the last dig found.",
        ],
        "known": [
            "Solana only. A very busy coin whose launch is more than 30,000 "
            "transactions back is marked partial and its first buyers are "
            "not guessed.",
        ],
    },
    {
        "version": "2026.09.25.393",
        "headline": "Alerts reach the home group now — the sender itself was broken",
        "fixed": [
            "<b>Not one routed alert had ever been sent.</b> The last step — "
            "the call that hands a card to Telegram — was written wrongly "
            "and failed every time, before Telegram was even asked. 110 "
            "alerts in a day, all failed at that one line. It is fixed and "
            "now has a test that runs the real thing.",
            "<b>/testalert proves delivery now.</b> It sends a sample card "
            "through the same path a real alert takes, to the rooms that "
            "receive real alerts, and replies with where it arrived and why "
            "anywhere else did not.",
            "<b>/health says why an alert did not arrive</b>, in the words "
            "that were recorded, and no longer reports the path as open "
            "while every send is failing.",
        ],
        "notes": [
            "The rooms that redeemed a code still get nothing unasked, and "
            "the admin DM still gets system messages only — that was "
            "working as intended.",
        ],
    },
    {
        "version": "2026.09.25.392",
        "headline": "History is read for the wallets you have seen, not every address in passing",
        "fixed": [
            "<b>The history reader was about to work through 16,000 "
            "addresses nobody had looked at.</b> RayTrack records every "
            "funder and counterparty it passes — about 42,000 wallets "
            "— and only ~2,700 of them were ever seen in a scan or an "
            "alert. History is now read for those observed wallets only, so "
            "the ones you care about are reached in days instead of weeks.",
        ],
    },
    {
        "version": "2026.09.25.391",
        "headline": "Every known wallet is now being scored, not just a few",
        "fixed": [
            "<b>Most wallets were never scored.</b> The wallet verdicts only "
            "covered a list nothing was adding to, and the SCORED tile "
            "counted an older measure. Every wallet RayTrack knows that has "
            "recorded trades now gets a verdict, a batch at a time, oldest "
            "first. The tile is now ASSESSED and says how many are measured "
            "or better and how many are still waiting.",
            "<b>Wallets nobody had looked at had no history to judge.</b> "
            "Every known Solana wallet is now queued to have its history "
            "read once, most valuable first — after the wallets your "
            "scans find, never instead of them.",
        ],
        "added": [
            "<b>History reads can use their own Helius key.</b> With "
            "HELIUS_BACKFILL_API_KEY set, reading wallet history no longer "
            "competes with live alerts for the same key, and runs three "
            "times faster.",
        ],
        "known": [
            "A wallet is only judged on the trades RayTrack has read, so "
            "until its history is read it shows as awaiting history rather "
            "than with a verdict.",
        ],
    },
    {
        "version": "2026.09.25.390",
        "headline": "Dashboard sections can no longer get stuck invisible",
        "fixed": [
            "<b>A dashboard section could stay invisible.</b> Sections fade "
            "in as they scroll into view, and one the browser failed to "
            "report stayed hidden with its content underneath. Anything on "
            "screen now appears within a second regardless, and sections "
            "further down still fade in when you reach them.",
        ],
    },
    {
        "version": "2026.09.25.389",
        "headline": "Linked wallets count once, and the wallet clean-up is on the dashboard",
        "added": [
            "<b>Wallets that are probably one operator count once</b> "
            "everywhere a crowd is counted — token consensus, early "
            "buyers and the multiple-wallets and coordinated-buy cards now "
            "say how many are independent. Two wallets set up by the same "
            "private funder no longer trigger a “multiple wallets” "
            "card at all: that is one operator, not a crowd.",
            "<b>/wallet and /walletcheck</b> show RayTrack's verdict on the "
            "wallet — its evidence level, trading and signal quality, "
            "and how complete its history is — or say it has not been "
            "assessed yet.",
            "<b>Dashboard: Wallet Clean-up.</b> Sort the whole wallet "
            "population into notable, proven, measured, poor, insufficient, "
            "infrastructure and linked, see why each wallet landed where it "
            "did, and only then confirm — it takes wallets out of the "
            "rankings and never out of the database.",
            "<b>Dashboard: Operators</b> (groups of linked wallets and the "
            "evidence behind each) and <b>Sources</b> (how many wallets each "
            "way of finding them later proved worth following).",
            "<b>Every wallet page</b> now shows whether its buys were worth "
            "following: the move after each buy, how much of the peak it "
            "caught, and how much was left for someone a few minutes "
            "behind. Top Wallets can sort by it.",
        ],
        "fixed": [
            "<b>The old database file gave nothing back.</b> A week of old "
            "rows was deleted every pass and the file never shrank; it now "
            "returns the space to the volume.",
        ],
        "notes": [
            "Dormant wallets are never removed or taken out of rankings by "
            "the clean-up.",
        ],
        "known": [
            "Operator groups are evidence of a link, not proof of common "
            "ownership, and a shared exchange never links anyone.",
        ],
    },
    {
        "version": "2026.09.25.388",
        "headline": "Find the best traders of any token, and see whether a wallet's buys were worth following",
        "added": [
            "<b>/toptraders &lt;CA&gt;</b> — the best historical traders "
            "of a token, including wallets that have already sold out. It "
            "reads the token's own on-chain history, ranks the top 30 by "
            "realised profit on that token, and then judges each one on its "
            "WHOLE record: ranking first on one token is not the same as "
            "being a good wallet, and the card keeps the two apart. Solana "
            "for now.",
            "<b>What happened after each buy.</b> For tracked wallets, the "
            "token's move 5 minutes to 24 hours later, the best and worst it "
            "got, how much of the peak the wallet actually caught, and how "
            "much was left for someone following a few minutes behind.",
            "<b>Alerts name a proven wallet.</b> A dormant wallet with a good "
            "record now arrives as GOOD DORMANT BUY, with its recorded "
            "profit — called verified only when its full history has "
            "been read.",
            "<b>Wallets that are probably one operator count once.</b> Twenty "
            "wallets funded from the same private source no longer read as "
            "twenty wallets agreeing. Shared exchanges never link anyone.",
            "<b>The dashboard Wallets pages</b> show each wallet's evidence "
            "level, quality, characteristics and the reasons for each; split "
            "dormant wallets into proven and unproven; add performance, "
            "consistency, recency and confidence to every wallet page, with "
            "charts; and export the full matching list, not just the page "
            "you are on.",
            "<b>A wallet clean-up</b> that sorts the whole population into "
            "notable, proven, measured, poor, insufficient, infrastructure "
            "and linked — previewed before anything changes, and it only "
            "takes wallets out of rankings, never out of the database.",
        ],
        "notes": [
            "Dormant wallets are never excluded or removed by the clean-up, "
            "whatever they score.",
        ],
        "known": [
            "/toptraders reads a bounded slice of a token's history and says "
            "how much it covered; very busy tokens are partial.",
            "Prices are sampled about every 30 minutes, so the 5, 15 and 30 "
            "minute figures after a buy are often unknown rather than zero.",
        ],
    },
    {
        "version": "2026.09.25.387",
        "headline": "Wallets are judged on evidence now, not on one lucky trade",
        "fixed": [
            "<b>/status showed every user's tracked wallets as “your "
            "list”.</b> It now counts only your own, in a group as well "
            "as in DM.",
            "<b>The busiest wallets were missing their newest trades.</b> "
            "The ledger read a wallet's first 5,000 trades and silently "
            "dropped the rest, so recent results were wrong exactly for the "
            "most active wallets. It now reads every trade.",
            "<b>/wallet</b> read a list nothing has written to in months "
            "and reported in SOL. It now reads the same ledger as "
            "/walletcheck and the dashboard, in dollars.",
            "<b>/help</b> no longer lists retired features, and no longer "
            "claims that alerts from a group list arrive in your DMs — "
            "they arrive in the group.",
        ],
        "added": [
            "<b>Every wallet now has an evidence level</b> — new, "
            "insufficient, early, measured, consistent, proven, notable "
            "— and a trading quality, a signal quality, a data "
            "confidence and its characteristics (dormant, freshie, whale, "
            "rich), kept separate rather than blended into one score. Each "
            "comes with the reasons behind it.",
            "<b>A two-trade +800% wallet can no longer outrank a proven "
            "one.</b> Rankings apply the evidence level first, and one-hit "
            "wonders, outlier-dependent and deteriorating wallets are "
            "flagged as such.",
            "<b>Profit factor, expectancy, drawdown, loss streaks, median "
            "win and loss, holding times, profitable-token share, and P&amp;L "
            "with the best trade and the top three taken out</b> — per "
            "window, now including 7 days and the last 100 trades.",
            "<b>Wallet alert cards</b> lead with what happened and end with "
            "why it matters.",
            "<b>The dashboard</b> moves between pages smoothly, says when "
            "what you are looking at is out of date, and works on a phone.",
        ],
        "removed": [
            "The old investigation engine and the learning pages: Engine, "
            "Patterns, Learning, Model Lab, Case Lab and Scan Intelligence "
            "are gone. Data Foundation moved to Providers.",
        ],
        "notes": [
            "Dormant wallets are never removed, whatever they score — "
            "they are classified and kept.",
        ],
        "known": [
            "Signal quality needs measured alert outcomes, so most wallets "
            "read UNPROVEN on it until they have some.",
        ],
    },
    {
        "version": "2026.09.25.386",
        "headline": "DEX Radar and launch tracking are retired",
        "fixed": [
            "<b>Both have been removed from the product entirely.</b> No "
            "worker starts them, no page serves them, no command reaches "
            "them, and their tables are dropped. They were chain-wide "
            "token monitoring, which is the one thing this bot is "
            "deliberately not: it is wallet-first.",
            "<b>The launch record alone was 844MB of a 2,542MB store</b> "
            "— the largest table by a wide margin, on a plan billed "
            "by usage, holding 1.2M rows nothing read. Dropping it and "
            "the radar's five tables is the biggest reduction this "
            "store has had.",
            "<b>Gone from Telegram:</b> /dexradar, /deployintel and "
            "/deployerstatus, and the Deployments section of /help. "
            "<b>Gone from the dashboard:</b> the Radar and Deployments "
            "pages and everything under them.",
            "<b>Nothing wallet-first was touched.</b> Tracked wallets, "
            "the watchlist, discovery, the ledger, alerts and every "
            "wallet page work exactly as before. The two checks that "
            "watch your tokens for volume surges and coordinated buying "
            "only lived in the radar's file by accident — they "
            "moved rather than went.",
            "<b>A watch the radar opened still reads as one.</b> Those "
            "watches are still open and still say where they came from; "
            "a retired source is not a blank one.",
        ],
    },
    {
        "version": "2026.09.25.385",
        "headline": "Every coin the radar lets in is now checked against your filter",
        "fixed": [
            "<b>The radar stopped at 200 coins a pass.</b> 242 got in and "
            "only 200 were checked — and the ones left out were the "
            "trending and paid coins, which have the freshest numbers. "
            "All of them are checked now.",
            "<b>The condition count is right.</b> The Radar page counted "
            "empty floors such as “age at least 0” as conditions.",
        ],
    },
    {
        "version": "2026.09.25.384",
        "headline": "The radar says when your filter asks for something it never lets in",
        "fixed": [
            "<b>A Launchpad the radar can never match is now named.</b> "
            "The radar only lets in coins born on Pump.fun, so a "
            "Launchpad set to anything else — Meteora, say — means "
            "nothing can ever show. The Radar page and /dexradar now say "
            "so in one line, instead of “wrong dex” on every coin.",
            "<b>Coins from the paid DexScreener feed can get in.</b> They "
            "were refused every time because nothing looked up their "
            "pool.",
            "<b>More Solana coins per pass.</b> While the radar is "
            "Pump.fun-only, coins from other chains no longer take its "
            "slots, and pools read today come before stale ones.",
        ],
    },
    {
        "version": "2026.09.25.383",
        "headline": "The radar was judging graduated coins on their launch-day numbers",
        "fixed": [
            "<b>Why the radar stayed empty.</b> It let in coins that had "
            "graduated from Pump.fun, then judged them on the liquidity "
            "they had on the bonding curve — about $3,000, against a "
            "$25,000 floor — so almost nothing could ever pass. Coins are "
            "now judged on their pool as it is today. Tested on live "
            "data: the same 75 coins went from 0 passing to 29.",
            "<b>Stale numbers get re-read first.</b> When a coin the "
            "radar is about to judge has no fresh reading, its pool is "
            "looked up on the next pass, before anything else.",
            "<b>A PumpSwap coin can no longer be marked “still on the "
            "curve” again</b> by a later look at its old curve pool.",
            "<b>“Liquidity grew” alerts can fire again.</b> They were "
            "comparing launch-day liquidity with itself.",
        ],
    },
    {
        "version": "2026.09.25.382",
        "headline": "A bucket showing zero now tells you what rejected them",
        "fixed": [
            "<b>“16 did not match your filter” with the reason behind a "
            "click is what made the radar read as broken.</b> Every "
            "bucket said zero and none of them said why. The counts were "
            "already there — the page now prints the top reasons instead "
            "of asking you to go and get them.",
            "<b>And the strip shows the range it is working to.</b> If "
            "your filter stops at $500k, sizes above it are not offered "
            "— correct, but saying nothing about it turns “where is "
            "500k+?” into a bug report. It now says.",
        ],
    },
    {
        "version": "2026.09.25.381",
        "headline": "One range should not become seven buckets",
        "fixed": [
            "<b>Pressing a size bucket brought the ones below your floor "
            "straight back.</b> The bucket list is built from your "
            "market-cap range, and pressing one deliberately sets that "
            "range aside — so the list was being rebuilt with no floor "
            "at all. Those two now use separate copies.",
            "<b>And sizes holding nothing are folded away.</b> You set "
            "one range; being handed seven sub-buckets, most of them "
            "empty, is the filter asking you to filter again. They are "
            "one click away under “+N empty” when a bucket that "
            "considered coins and passed none is the thing you want to "
            "see.",
        ],
    },
    {
        "version": "2026.09.25.380",
        "headline": "A greyed-out button now tells you why",
        "fixed": [
            "<b>Run holder scan sat greyed out with no explanation.</b> "
            "Three different things switch it off — a scan already "
            "running, an empty box, or a chain that has no holder source "
            "— and all three looked identical.",
            "<b>It now says which, and names the missing source</b> when "
            "that is the reason, because “Solscan is not on this plan” "
            "is something you can act on and “unsupported” is not.",
            "<b>Checked across all eighteen pages:</b> no blank pages, no "
            "console errors, and no greyed-out control left without a "
            "reason.",
        ],
    },
    {
        "version": "2026.09.25.379",
        "headline": "A wallet nobody has scored has not scored zero",
        "fixed": [
            "<b>Three filters on the dormant list were treating "
            "“not measured” as “scored zero”.</b> The same wallets were "
            "shown either way — but when one was missing, the answer "
            "“below your threshold” was not true; “never measured” was.",
        ],
    },
    {
        "version": "2026.09.25.378",
        "headline": "Coordinated buying is now spotted on watched coins",
        "fixed": [
            "<b>The radar can see wallets buying together.</b> Three or "
            "more inside half a minute, with the window, the combined "
            "size, and the shared funder when there is one.",
            "<b>This already existed and could only be reached by "
            "running a scan yourself</b> — so a coin the radar was "
            "watching was never checked for it. It now reads trades the "
            "bot already recorded, so it costs nothing extra.",
            "<b>One wallet buying five times is one wallet</b>, two "
            "wallets is not a group, a shared exchange is not a "
            "relationship, and three tiny buys with perfect timing are "
            "still three tiny buys.",
            "<b>Nothing is ever called verified.</b> A tight window "
            "beside a shared funder is a pattern, not proof, and the "
            "alert says so and says what it was working from.",
        ],
    },
    {
        "version": "2026.09.25.377",
        "headline": "No upper market-cap limit, and five years of history",
        "fixed": [
            "<b>The 5M+ bucket said “0 shown of 26 considered” because "
            "there was a $5M ceiling on the filter.</b> Coins were being "
            "counted into a bucket and then refused from it for being "
            "too big. There is no upper limit now.",
            "<b>The radar reaches back five years</b>, not one. A coin "
            "that graduated two years ago and is trading today is worth "
            "watching for exactly the same reason as one from this "
            "morning.",
            "<b>And the two-day age limit is gone from the live filter</b>, "
            "which was rejecting every mature coin before any other "
            "condition was even read.",
            "<b>Your own floor is untouched</b> — only the ceilings "
            "nobody chose were removed.",
        ],
    },
    {
        "version": "2026.09.25.376",
        "headline": "The alert path is open, and now says so",
        "fixed": [
            "<b>/health shows whether anything can be delivered at all</b> "
            "— how many of your rooms have routing rules, and the "
            "sentence that explains it when none do. That was the one "
            "thing nobody could see while every other number looked "
            "healthy.",
            "<b>It names the gate that is actually shut</b> rather than "
            "listing the two it might be. Both were shut here in turn, "
            "and while the message offered a choice it was impossible to "
            "tell which — or that the first had been fixed.",
            "<b>And it stops calling itself broken once it is fixed.</b> "
            "Alerts addressed before the path opened were keeping the "
            "warning alive for a day after it stopped being true.",
        ],
    },
    {
        "version": "2026.09.25.375",
        "headline": "Alerts can actually arrive now",
        "fixed": [
            "<b>There were two shut doors, not one.</b> The last release "
            "opened delivery for this room and nothing still arrived — "
            "19 alerts were addressed in 24 hours and none was sent, "
            "because the room had no routing rules at all and “no rule” "
            "means refuse.",
            "<b>The thing that sets those rules up had already run and "
            "done nothing.</b> It marked itself finished on an early "
            "start before this room had been discovered, so it seeded "
            "nothing and could never run again.",
            "<b>A room with no rules whatsoever is now set up "
            "regardless</b> — that can only mean it was never reached, "
            "and there is nothing of yours to overwrite. Anything you "
            "have switched off yourself stays off, and rooms the bot was "
            "invited to are still not touched.",
        ],
    },
    {
        "version": "2026.09.25.373",
        "headline": "The status check is four times faster",
        "fixed": [
            "<b>Two diagnostics were costing nearly three seconds of "
            "every status check.</b> One of them built a hundred detailed "
            "explanations and kept six numbers out of them; the other "
            "counted 1.2 million rows. Both move by a handful of rows a "
            "minute, and the dashboard asks for them constantly.",
            "<b>They are worked out once every ten minutes now</b> rather "
            "than on every request.",
            "<b>And the check reports what each part of it cost</b>, "
            "which is how these two were found after three rounds of "
            "guessing wrong.",
        ],
    },
    {
        "version": "2026.09.25.372",
        "headline": "The slow part of the status check was asking the same thing twice",
        "fixed": [
            "<b>Timing every block found it: one of them was 3.2 of the "
            "4.1 seconds.</b> Inside it, the supervisor summary was being "
            "built twice on every single status check — once for its own "
            "panel and once to decide one word.",
            "<b>It is built once now</b>, and that block times its own "
            "parts too, so whatever is left names itself.",
        ],
    },
    {
        "version": "2026.09.25.367",
        "headline": "The status check now says which part of it is slow",
        "fixed": [
            "<b>/health takes four seconds against half a second for "
            "everything else on the same server</b>, and three rounds of "
            "reading the code guessed wrong about which part. It is "
            "twenty separate blocks, any of which can turn slow as a "
            "table grows.",
            "<b>Each block is timed now</b> and the slowest are reported, "
            "so the next time something gets slow it names itself instead "
            "of needing to be hunted.",
        ],
    },
    {
        "version": "2026.09.25.365",
        "headline": "The queue panel was reading the same rows six times over",
        "fixed": [
            "<b>Every figure about the enrichment queue asked the "
            "database the same question separately</b> — the oldest, "
            "what is expiring, what has no deadline — so one status "
            "check read 1.2 million rows six times. It reads them once "
            "now and the answers are identical.",
            "<b>And what counts as “still waiting” is defined in one "
            "place</b>, which is how those six figures would eventually "
            "have started disagreeing with each other.",
        ],
    },
    {
        "version": "2026.09.25.364",
        "headline": "The status check was holding up everything else",
        "fixed": [
            "<b>/health took 4.2 seconds and ran all of it in the way of "
            "everything else</b> — incoming alerts, the workers and every "
            "dashboard panel queued behind a status check, and the status "
            "bar asks for it constantly.",
            "<b>It now runs out of the way, and repeats within three "
            "seconds are free.</b>",
            "<b>The Settings page was blank with an error</b> for anyone "
            "who has not switched the operations layer on — which is the "
            "default. It now shows what is off and why, instead of "
            "nothing at all.",
        ],
    },
    {
        "version": "2026.09.25.363",
        "headline": "Pump.fun coins do not graduate to Raydium any more",
        "fixed": [
            "<b>This is why the radar was nearly empty, and it is not a "
            "bug.</b> The rule asked for coins that had reached Raydium. "
            "Of 50 Pump.fun coins the price index could answer for, "
            "<b>none were on Raydium</b> — they graduate onto PumpSwap, "
            "Pump.fun’s own exchange, which did not exist when that rule "
            "was written.",
            "<b>Reaching PumpSwap now counts as graduating</b>, which is "
            "what the rule was always trying to say: still on the "
            "bonding curve is not ready, on a real exchange is.",
            "<b>PumpSwap still does not count as where a coin came "
            "from</b> — other coins trade there too, so it says where a "
            "coin went, never where it started.",
            "<b>And the radar now shows which exchanges it is finding</b>, "
            "so the next time a rule stops matching reality it says so "
            "instead of just going quiet.",
        ],
    },
    {
        "version": "2026.09.25.362",
        "headline": "An outage was being mistaken for an answer",
        "fixed": [
            "<b>If the price index was down, the radar treated silence as "
            "“this coin has no pool”</b> and set those coins aside for six "
            "hours. One bad minute could have shelved the whole queue.",
            "<b>Only coins the index actually replied about are set "
            "aside now.</b> Anything a failed request never reached stays "
            "in the queue for the next pass.",
            "<b>/health shows what the pass did</b> — how many were "
            "asked, answered, found on Raydium, and how many are still "
            "waiting. It only spoke up when it found something, so a "
            "failing pass looked identical to one that was never run.",
        ],
    },
    {
        "version": "2026.09.25.361",
        "headline": "One place was storing a market cap without saying it was one",
        "fixed": [
            "<b>Market cap and fully-diluted value are different numbers</b>, "
            "and three places record them. Two said which one they had "
            "written down; the third said nothing, so anything reading it "
            "later had to guess.",
            "<b>It now says.</b> Nothing about what gets measured changed — "
            "only that the record is explicit, which is what stops a "
            "locked-supply coin being shown a fully-diluted number under "
            "a market-cap heading.",
        ],
    },
    {
        "version": "2026.09.25.360",
        "headline": "The radar was asking about the same dead coins over and over",
        "fixed": [
            "<b>Yesterday’s fix asked where coins trade, and then asked "
            "about the same ones every single pass.</b> A coin that never "
            "graduated has no pool to find, so it answered nothing and "
            "was left untouched — meaning the few hundred dead ones at "
            "the front of the queue were re-read for ever and the coins "
            "behind them were never reached. 638 went to 624 and stopped.",
            "<b>A coin with nothing to find is now set aside</b> and "
            "looked at again in six hours — long enough for the queue to "
            "move, short enough that a coin graduating this afternoon is "
            "picked up today.",
        ],
    },
    {
        "version": "2026.09.25.359",
        "headline": "The radar now goes and asks where its coins trade",
        "fixed": [
            "<b>638 coins had a confirmed Pump.fun origin and were "
            "waiting on one unanswered question</b> — are they on Raydium "
            "yet. They were not rejected; nothing had ever looked. "
            "Everything that recorded an exchange until now did it by "
            "accident: whichever pool the scanner happened to catch, or "
            "the few hundred biggest by volume.",
            "<b>The radar now asks directly, thirty coins per request.</b> "
            "Four requests a pass, biggest liquidity first, and it only "
            "asks about coins it has never had an answer for.",
            "<b>That is what has been keeping plays off the radar</b> — "
            "not the rule being strict, but half of it never being "
            "checked.",
        ],
    },
    {
        "version": "2026.09.25.358",
        "headline": "Buttons that fit on a phone",
        "fixed": [
            "<b>The tracking form had six buttons crammed into one row</b>, "
            "and five of them showed as “…”. Telegram gives every button "
            "in a row the same width, so one long label makes the whole "
            "row unreadable — which is also why “Dormant / re-entry” came "
            "out as “Dormant / re-…” next to a short label that fitted.",
            "<b>Rows are now packed by how wide the labels actually are</b> "
            "rather than by a fixed count, and the longest names got "
            "shorter versions for the keyboard only — the full names stay "
            "everywhere there is room for them.",
            "<b>Two more keyboards had the same fault</b> and were fixed "
            "too: the watch extender and the Refresh button on a dormant "
            "list.",
            "<b>And the radar’s market-cap readings now record which "
            "exchange priced them</b>, which is how a coin gets "
            "recognised as having reached Raydium without any extra "
            "lookups.",
        ],
    },
    {
        "version": "2026.09.25.357",
        "headline": "The radar was offering size buckets your own filter rules out",
        "fixed": [
            "<b>Your range is $250K–$5M and the radar still showed "
            "“under 100k”, “100k–250k” and “5M+”.</b> Two of them had "
            "coins in, and 5M+ read 0 of 2 and always would — the filter "
            "cannot pass anything above its own ceiling.",
            "<b>Only buckets inside your range are shown now.</b> Raise "
            "the ceiling and 5M+ comes back; lower the floor and the "
            "small ones do. Nothing was deleted — they were out of range.",
            "<b>Clicking a bucket still answers the size question by "
            "itself</b>, exactly as before.",
        ],
    },
    {
        "version": "2026.09.25.356",
        "headline": "The radar can recognise a Pump.fun coin by its contract",
        "fixed": [
            "<b>The new rule was not strict, it was shut.</b> 1,119 coins "
            "looked at and none admitted, because the only way it could "
            "tell a coin came from Pump.fun was having watched it launch "
            "— and the scanner sees a fraction of the 55,000 pools a day "
            "Solana produces.",
            "<b>Pump.fun contracts end in “pump”, and that is part of the "
            "address itself</b> — not a name or a ticker anyone can "
            "choose. The radar now reads it, which is how a coin from "
            "last month qualifies without us having been there when it "
            "launched.",
            "<b>It still has to be on Raydium.</b> That half is unchanged, "
            "so a coin that has not graduated is still not on the radar.",
        ],
    },
    {
        "version": "2026.09.25.355",
        "headline": "A coin that reached Raydium was being un-graduated again",
        "fixed": [
            "<b>Graduating is permanent, and the radar was treating it as "
            "reversible.</b> The scanner keeps reporting a coin’s old "
            "bonding-curve pool after it moves to Raydium, and that was "
            "flipping it back — so a coin counted as graduated or not "
            "depending purely on which of its pools was looked at last.",
            "<b>A coin that has reached Raydium now stays there</b>, while "
            "moves between Raydium’s own pools still update as normal.",
        ],
    },
    {
        "version": "2026.09.25.354",
        "headline": "Volume alerts that can tell a surge from a spike",
        "fixed": [
            "<b>Watched coins now alert when volume is genuinely "
            "climbing</b> — and only then. One big buy does not count, "
            "and neither does a jump that falls back on the next "
            "reading: it has to hold.",
            "<b>Volume rising while the same people trade is ignored.</b> "
            "If the number of distinct buyers does not grow with it, that "
            "is the same money going round, not a coin being discovered.",
            "<b>And a big multiple on a tiny number is not a signal.</b> "
            "5x on $400 is noise with a flattering percentage.",
            "<b>The alert shows its working</b> — what the volume was "
            "before, how many readings held, and whether the buyer count "
            "broadened. When buyer numbers are not available it says so "
            "rather than letting silence read as a pass.",
        ],
    },
    {
        "version": "2026.09.25.353",
        "headline": "Compare and Behaviour can be downloaded now",
        "fixed": [
            "<b>The last two wallet screens with no download have one.</b> "
            "Compare and Behaviour join the other six — xlsx, csv, json "
            "or txt.",
            "<b>Comparing wallets exports every window side by side</b>, "
            "one row per wallet, with the reasoning behind each trust "
            "score carried alongside the number rather than left on the "
            "screen.",
            "<b>Behaviour exports every ranking in one sheet</b> you can "
            "filter, and takes the whole dataset rather than the fifteen "
            "rows that fit on the page.",
        ],
    },
    {
        "version": "2026.09.25.352",
        "headline": "The radar was dropping the one fact it was about to check",
        "fixed": [
            "<b>A coin with a confirmed Pump.fun origin was still being "
            "turned away for having no origin.</b> The check runs over the "
            "finished list, and the step that builds that list was leaving "
            "the origin out of it — so the check was reading a blank where "
            "the answer already was.",
            "<b>This also brings back coins recorded before the fix.</b> "
            "Anything already confirmed as Pump.fun now qualifies again "
            "once it has a Raydium pool, instead of waiting to be seen "
            "from scratch.",
        ],
    },
    {
        "version": "2026.09.25.351",
        "headline": "A token can only be born once, and it was being overwritten",
        "fixed": [
            "<b>The radar was storing where a coin was born and where it "
            "trades in the same place</b>, so the moment a Pump.fun coin "
            "graduated onto Raydium, the fact that it came from Pump.fun "
            "was erased. Every coin then looked like one or the other and "
            "never both — which is exactly what the new rule asks for, so "
            "nothing could ever qualify. 740 looked at, none admitted.",
            "<b>Those are two separate facts now.</b> Where it came from "
            "is kept for good; where it trades is updated as it moves. "
            "The graduation was already being seen on every scan and "
            "simply had nowhere to go.",
        ],
    },
    {
        "version": "2026.09.25.350",
        "headline": "The new source rule was letting three of four sources walk around it",
        "fixed": [
            "<b>The rule was only being applied to one of the radar’s "
            "four sources.</b> The launch feed was checked; the "
            "top/trending pools, the paid-listing feed and typed-in "
            "contracts were not. It is now applied once, to the finished "
            "list, so every source goes through the same door.",
            "<b>And it was looking in the place least likely to qualify.</b> "
            "It checked the newest launches for a Raydium pool — those "
            "are minutes old and still on their bonding curve, so the "
            "answer was no 164 times out of 200 and the radar showed "
            "nothing. It now also starts from the tokens that "
            "demonstrably do trade on Raydium and works back to where "
            "they came from.",
            "<b>A contract you type in yourself is still shown.</b> The "
            "rule is about what the radar goes looking for, not about "
            "refusing something you asked for by name.",
        ],
    },
    {
        "version": "2026.09.25.349",
        "headline": "The radar now shows how strict it is being",
        "fixed": [
            "<b>/health reports what the new source rule admitted and "
            "what it turned away.</b> The rule is deliberately strict, so "
            "a short list is the expected result — but “found nothing "
            "worth watching” and “was not allowed to look at anything” "
            "read identically from outside, and this radar has been "
            "called broken once already for exactly that confusion.",
        ],
    },
    {
        "version": "2026.09.25.348",
        "headline": "The radar now watches graduated Pump.fun tokens, and nothing else",
        "fixed": [
            "<b>The universe is Pump.fun tokens that have reached "
            "Raydium.</b> Born on the bonding curve, graduated onto "
            "Raydium — those, and nothing else. A token from another "
            "launchpad is out, and so is one whose origin cannot be "
            "established: unknown is refused rather than allowed "
            "through.",
            "<b>A token still on its curve is not in yet, and reaching "
            "PumpSwap is not reaching Raydium.</b> That is the "
            "difference between a launch feed and a radar.",
            "<b>Market cap now starts at $250K and stops at $5M</b>, and "
            "the two-day age ceiling is gone — a dex radar is supposed "
            "to see coins that are months old, not only this morning’s. "
            "If you had set either of those yourself, yours is kept.",
            "<b>The radar says what it dropped and why</b>, so a short "
            "list reads as a strict rule rather than a broken feed.",
        ],
    },
    {
        "version": "2026.09.25.347",
        "headline": "Alerts had never once reached Telegram",
        "fixed": [
            "<b>Every alert this bot has ever decided to send stopped one "
            "step short of sending.</b> Events were spotted, judged, "
            "saved, deduplicated and addressed to this room — and then "
            "filed as “would have sent” instead of going out. The "
            "delivery layer ships switched off so it cannot surprise a "
            "room it was invited to, and nobody had ever switched it on. "
            "From outside that is indistinguishable from a bot that does "
            "not work, which is exactly how it felt.",
            "<b>This room now receives them by default.</b> No setting to "
            "find, nothing to enable, and it survives restarts and "
            "redeploys.",
            "<b>Rooms the bot was invited to are unchanged</b> — they "
            "still receive nothing until somebody turns them on "
            "deliberately. The default covers the owner’s own room and "
            "nothing else, so this cannot start messaging anyone who did "
            "not ask for it.",
        ],
    },
    {
        "version": "2026.09.25.346",
        "headline": "The launches table was filed twice under the same key",
        "fixed": [
            "<b>The biggest table in the store kept its own copy of a "
            "lookup the table already had built in.</b> 1.2 million "
            "launches indexed a second time under exactly the same two "
            "columns — about 84 MB for something no query could tell "
            "apart. Checked against 120,000 rows first: every lookup "
            "keeps the same plan and the same speed.",
            "<b>Eleven of these were found, and ten are being kept on "
            "purpose</b> — they sit on small tables where the saving is "
            "nothing and one of them serves a lookup that was "
            "specifically tuned. A check now fails the build if a new "
            "one appears, so the next is caught when it is written.",
        ],
    },
    {
        "version": "2026.09.25.345",
        "headline": "The size report was blind to the lookup tables and to its own leftovers",
        "fixed": [
            "<b>It was counting the records and not the lookup tables "
            "built over them.</b> The launches table keeps seven, so "
            "every launch is filed eight times over — measured at more "
            "than twice the cost of the records themselves. Reported "
            "separately now, because a bulky table and a bulky set of "
            "lookups are fixed differently.",
            "<b>And it only looked at tables it already knew about.</b> "
            "A leftover table sitting on the disk from deleted work was "
            "invisible to every count — which is exactly how four of "
            "them went unnoticed before. The list now comes from the "
            "disk rather than from the code.",
        ],
    },
    {
        "version": "2026.09.25.344",
        "headline": "The biggest table was not the one filling the disk",
        "fixed": [
            "<b>The clear-out worked: 5,411 MB down to 2,444 MB, in 84 "
            "seconds.</b> Just under 3 GB handed back to Railway, and the "
            "store now keeps itself trim without ever needing that again.",
            "<b>But it is growing back at about 1 GB a day</b>, and the "
            "table everything pointed at was not the cause. The longest "
            "list in the store — 1.2M launches — accounts for 30 MB of "
            "that. The fourteen longest lists together account for an "
            "eighth of it.",
            "<b>/health was ranking tables by how many rows they hold, "
            "which is the wrong question.</b> A few thousand rows of "
            "large text outweigh a million small ones, so whatever is "
            "actually taking the space did not appear on the list at "
            "all. It now reports size as well as count.",
        ],
    },
    {
        "version": "2026.09.25.343",
        "headline": "Most of what Railway was charging for was empty space",
        "fixed": [
            "<b>The store is 5,411 MB and holds roughly 1,400 MB of "
            "data.</b> Deleting a row does not give the disk back — "
            "SQLite keeps the page for its own reuse and the file never "
            "shrinks. After clearing out 1.95M checkpoints and 2.69M "
            "learning rows, every byte of that ground was still being "
            "billed, which is also why moving to a bigger plan changed "
            "nothing.",
            "<b>The space can now be handed back without a rebuild.</b> "
            "The reclaim pass returns free pages to the volume a little "
            "at a time, so the file tracks what is actually in it instead "
            "of only ever growing.",
            "<b>/health now shows how much of the file is empty</b>, "
            "which was the one number nobody had.",
            "<b>The cache never deleted an expired row.</b> Every entry "
            "carried the time it died and nothing ever removed one — they "
            "were invisible to readers and still on the disk, which is "
            "why it went unnoticed.",
            "<b>Two indexes were second copies of two others</b> and have "
            "gone: 223,185 rows were indexed twice over for a lookup "
            "nothing used.",
        ],
    },
    {
        "version": "2026.09.25.342",
        "headline": "The wallet queue was re-reading wallets it had already finished",
        "fixed": [
            "<b>The queue was not filling up with new wallets at all — "
            "it was recycling ones already read.</b> Finished and "
            "part-finished reads were being asked for again and going "
            "back to the end of the line: finished dropped from 698 to "
            "498 and part-done from 790 to 581 while the queue climbed "
            "from 697 to 840. The last two releases capped new arrivals, "
            "which is why the number kept going up anyway.",
            "<b>Asking again now counts as queueing.</b> Past the limit, "
            "a wallet that has already been read keeps what it has "
            "instead of going back in line — so the queue drains instead "
            "of chasing its own tail.",
            "<b>Opening a wallet still re-reads it.</b> That is the "
            "difference between something in the background asking again "
            "and you asking.",
        ],
    },
    {
        "version": "2026.09.25.341",
        "headline": "The wallet queue kept growing, because the brake was on the wrong thing",
        "fixed": [
            "<b>Last release put a limit on the sweep that queues wallet "
            "histories, and the queue kept growing anyway</b> — 589 to "
            "697 within the hour. The sweep was never the main source: a "
            "scan queues its own top wallets directly, and that path had "
            "no limit at all.",
            "<b>The limit now sits on the request itself</b>, so every "
            "path has to pass it. Ask for seventy background reads and "
            "sixty are taken; the rest are turned down and say so, "
            "rather than joining a line nobody reaches the end of.",
            "<b>A wallet you open is never turned down</b>, and one "
            "already waiting is still moved to the front when you open "
            "it — the limit exists to keep room for exactly those.",
        ],
    },
    {
        "version": "2026.09.25.340",
        "headline": "The wallet history queue was growing faster than it could ever be read",
        "fixed": [
            "<b>A wallet could say “queued” for a day and never be "
            "read.</b> Measured on the live queue an hour apart: 341 "
            "wallets waiting, then 562, with the oldest at nearly 25 "
            "hours — while each read takes three seconds and almost none "
            "of them fail. Nothing was broken; the list was simply "
            "growing faster than the hour’s budget could work through "
            "it.",
            "<b>One half of the queue had a brake and the other did "
            "not.</b> The sweep that queues wallets from past scans "
            "checks how long the line already is before adding more. The "
            "one that queues newly-found wallets did not, so it added "
            "eight every half hour no matter what was waiting. It now "
            "waits too.",
            "<b>A wallet you open is still read straight away.</b> It "
            "does not count against that limit and is never held back — "
            "the limit exists to keep room for exactly those.",
        ],
    },
    {
        "version": "2026.09.25.339",
        "headline": "The radar was filling in only a third of what it knows",
        "fixed": [
            "<b>Most columns on the radar were blank for every token, "
            "and the data was there all along.</b> The reads that fill "
            "holders, trades, buys, sells and dev behaviour only ever "
            "ran over tokens the launch feed caught — they were written "
            "when that was the whole radar. Two sources later it is not, "
            "so everything from them arrived empty. Measured on 178 real "
            "contracts pulled off the dex: nine columns blank on every "
            "single row.",
            "<b>And the exchange was handing us trade counts we were "
            "throwing away.</b> The same response that gives a pool its "
            "price also carries the day's buys, sells and separate "
            "buyers — five of your filter conditions, free, in data "
            "already being read and discarded. Those columns now fill "
            "for every traded token.",
            "<b>A token that paid for its listing showed a cut-up "
            "address where its name should be</b>, because that feed "
            "reports who paid rather than what the token is called — "
            "while the name sat in our own records the whole time.",
        ],
    },
    {
        "version": "2026.09.25.338",
        "headline": "Opening a wallet now jumps it to the front of the history queue",
        "fixed": [
            "<b>A wallet page could sit on “NOT MEASURED” for a day.</b> "
            "It asked for the wallet’s trade history only when nothing "
            "had been requested yet — but the discovery sweep had "
            "usually already queued it in the background, so opening the "
            "page changed nothing and it waited its turn behind "
            "everything else. Measured on the live queue: 362 waiting, "
            "the oldest 24 hours old, while each one takes three seconds "
            "to run.",
            "<b>Opening a wallet now moves it to the front</b> and past "
            "the hourly budget that holds background reads back. "
            "Somebody is looking at that one — that is what the priority "
            "is for.",
            "<b>The figures themselves were right, and stay right.</b> "
            "A cost basis nobody has read is NOT MEASURED, never $0: "
            "zero would say the wallet lost nothing when the truth is "
            "that nothing has been read. The provider’s own numbers sit "
            "beside them, labelled as theirs, never mixed in.",
        ],
    },
    {
        "version": "2026.09.25.337",
        "headline": "The radar sees what is being traded, not only what it watched arrive",
        "fixed": [
            "<b>A contract with $233k market cap, $22k liquidity and "
            "$149k of daily volume was simply not on the radar</b> — and "
            "could not have been. The launch feed only ever sees pools "
            "as they are CREATED, and it covers about thirty seconds of "
            "Solana per page against fifty-five thousand new pools a "
            "day, with roughly one call in eleven refused. A pool missed "
            "in that gap is missed for good, because that feed never "
            "shows it again. Widening the window could not help: there "
            "was no record to widen to.",
            "<b>So the radar now also reads what is actually traded</b> "
            "— the busiest pools and the trending ones, on every chain. "
            "Measured on a live run: 186 tokens, pool ages from hours to "
            "1,741 days, and they arrive already priced, so they can be "
            "filtered the moment they land.",
            "<b>It is paced on purpose.</b> Fired back to back the same "
            "reads were refused after the sixth, taking every chain but "
            "Solana down with them — so it waits between pages, runs on "
            "the ten-minute pass, and backs off rather than giving up on "
            "a chain when it is told to slow down.",
            "<b>And it is honest about its reach:</b> the feed stops at "
            "ten pages, so this is the busiest two hundred pools per "
            "list per chain — a bounded sample of what is trading, not "
            "the whole exchange.",
        ],
    },
    {
        "version": "2026.09.25.336",
        "headline": "A year of contracts, and a list that only holds what passed",
        "fixed": [
            "<b>The radar reaches back a year, not a month.</b> “I need "
            "ca’s from a year old too, months, weeks old too — that’s "
            "what is called dex radar.” Measured before changing it: "
            "over 200,000 launches, a two-year window scans FASTER than "
            "a thirty-day one, because the page fills its limit sooner "
            "from a denser set. The window was never what made it cheap.",
            "<b>A token below your market cap is gone from the list, "
            "not shown with a cross beside it.</b> Anything you were "
            "watching used to be exempt from your own filter, so a "
            "filter that rejects most things left you a table of "
            "nothing but your watchlist and no launches at all. “Show "
            "what failed” still brings every reject back, and the "
            "Watching tab still shows every watch whatever the filter "
            "says.",
            "<b>Tokens that paid DexScreener now carry a market cap.</b> "
            "That feed reports who spent, never what the pool is worth, "
            "so every one of them was landing in “unpriced” where no "
            "size filter could reach it. They are priced in batches of "
            "thirty — 59 of them in two calls on the first live run.",
        ],
    },
    {
        "version": "2026.09.25.335",
        "headline": "The radar watches what has paid DexScreener, not only what it saw launch",
        "fixed": [
            "<b>Tokens that paid DexScreener are on the radar now.</b> "
            "A profile or a boost costs real money and is bought by "
            "somebody who wants the token found — it is not a verdict on "
            "the token, but it separates a team that spent on being seen "
            "from the forty thousand pools a day nobody is behind.",
            "<b>They appear even when the launch feed never caught "
            "them.</b> That was the gap: a token whose pool predates the "
            "feed, or that opened somewhere the feed does not watch, was "
            "invisible no matter how far back the window reached — "
            "widening a window cannot add a row nobody ever wrote. These "
            "arrive from their own feed instead.",
            "<b>And it is a filter:</b> Paid DexScreener — any, only "
            "those that paid, or only those that have not. Like the "
            "other conditions it is set aside rather than silently "
            "rejecting everything if that feed has not been read yet.",
            "<b>It costs three calls a pass and no key</b>, because the "
            "feed hands back whole lists — the newest profiles, the "
            "newest boosts and the most-boosted — rather than needing to "
            "be asked about each token.",
        ],
    },
    {
        "version": "2026.09.25.334",
        "headline": "Pressing a size band asked a question that could not be answered",
        "fixed": [
            "<b>A market-cap band could be permanently empty, by "
            "arithmetic.</b> Pressing “500k–1M” asked for tokens worth "
            "over $500k that ALSO pass your under-$500k ceiling — "
            "nothing can be both. Your floor did the same to “under "
            "100k”, which is where 1,942 of your 2,017 launches live, so "
            "the band holding almost everything showed almost nothing.",
            "<b>A band is a size question, so it now replaces your size "
            "filter instead of arguing with it.</b> Press one and your "
            "market-cap minimum and maximum step aside for as long as it "
            "is pressed; every other condition still applies and nothing "
            "you saved is changed. The page says so rather than dropping "
            "a filter quietly.",
        ],
    },
    {
        "version": "2026.09.25.333",
        "headline": "The radar was judging 200 launches and rejecting them on data it does not have",
        "fixed": [
            "<b>The page was only ever looking at 200 launches.</b> It "
            "was using the sweep’s per-pass limit — the sweep gets "
            "through a month by running every ten minutes, but the page "
            "runs once, so a thirty-day universe was showing you its "
            "newest page and calling that everything. It now reads up to "
            "2,000, measured at the same speed.",
            "<b>You could not type a market cap in.</b> The note beside "
            "that one control refused to shrink and squeezed its two "
            "input boxes down to nothing — so a saved filter’s hidden "
            "minimum went on rejecting 202 of 217 launches with no way "
            "on screen to change it. The note now sits under the "
            "control, and nothing silently raises a number you type "
            "below $100,000 any more.",
            "<b>And the big one: a condition almost nothing can answer "
            "was rejecting everything.</b> A handful of tokens somebody "
            "had scanned by hand made “at least 60 holders” look like a "
            "working condition, over a launch feed that carries no "
            "holder counts at all — so it threw out every launch nobody "
            "had scanned. A condition under a tenth of the window can "
            "answer is now set aside and named, like the others. On a "
            "filter that was finding nothing, that is the difference "
            "between 0 plays and nearly a thousand.",
            "<b>Opening a market-cap band now splits it by age</b> — "
            "under an hour, 1–6h, 6–24h, 1–7 days, over a week — "
            "because inside one size bracket every row is the same size "
            "and age is what tells them apart.",
            "<b>Watches are grouped by chain</b>, columns that are empty "
            "for every row are dropped instead of drawn as a column of "
            "dashes, and only a note that wants something from you stays "
            "amber — there were four stacked yellow boxes competing.",
        ],
    },
    {
        "version": "2026.09.25.332",
        "headline": "The bands were counting one token five times, and the radar could not see a token that grew",
        "fixed": [
            "<b>Clicking a market-cap band showed coins from other "
            "bands.</b> Every launch was being counted into its own band "
            "AND every band above it, so a $120k launch appeared in "
            "“100k–250k”, “250k–500k”, “500k–1M”, “1M–5M” and “5M+” at "
            "once. The numbers on the chips never added up to the "
            "universe and the list behind one never matched the count on "
            "it. One launch, one band.",
            "<b>A token was judged on what it was worth the day it "
            "launched, for ever.</b> The radar only read a pool that was "
            "worth $100,000 when the feed first caught it — so a "
            "contract trading today with real liquidity and real volume "
            "was never looked at, because it had opened small weeks ago. "
            "A pool is now read if it was worth something at birth <i>or</i> "
            "has money in it now.",
            "<b>And that $100,000 was not your setting.</b> It was fixed "
            "in the code, separate from the Min MC you choose in "
            "Controls — so setting $10,000 there changed nothing, "
            "invisibly. Market cap is your filter’s decision now; the "
            "universe only asks whether there is anything to buy.",
            "<b>Watches are grouped by chain</b>, instead of one list "
            "you had to read every row’s chain badge to use.",
            "<b>A condition nothing in the window can answer is set "
            "aside rather than silently rejecting everything</b>, which "
            "is what the Scanner tab already did — the page and the "
            "sweep were disagreeing, so the page could show a launch as "
            "qualifying that the radar never recorded. Whatever is set "
            "aside is named.",
        ],
    },
    {
        "version": "2026.09.25.331",
        "headline": "Two things the new radar got wrong about its own numbers",
        "fixed": [
            "<b>With the Radar page open, the sweep lost its place.</b> "
            "The scanner, the Telegram card and the sweep all read the "
            "launch window through one function, and it was handing back "
            "“where to read from next” in a single shared slot — so a "
            "sweep could save the page’s position instead of its own and "
            "start over at the newest launches, which is the problem the "
            "cursor was added to solve. Each read now keeps its own place.",
            "<b>A three-week-old price was being treated as today’s.</b> "
            "The radar re-prices a launch so one that has grown past your "
            "market-cap floor can still be caught — but it took the most "
            "recent reading on file whatever its age. A reading older "
            "than a day is no longer used; the launch falls back to its "
            "price at detection and says the number is not fresh.",
        ],
    },
    {
        "version": "2026.09.25.330",
        "headline": "The radar can see the whole chain now, and a promotion finally reaches you",
        "fixed": [
            "<b>Picking a launchpad rejected every token.</b> The chip "
            "stored one spelling and the launch feed stores another for "
            "the same platform, and the two were compared letter by "
            "letter — so the first condition anybody reaches for matched "
            "nothing, ever. Both sides now go through the one table that "
            "knows “pump”, “pump-fun” and “pumpswap” are one place.",
            "<b>Two of the launchpad chips were not launchpads.</b> "
            "Raydium and Uniswap are where tokens trade, not where they "
            "are made, so choosing either asked for something nothing "
            "could ever be. The chips are built from the real list now.",
            "<b>The $100k filter was reading the price a token was BORN "
            "at.</b> On Solana that is the bonding curve — measured "
            "against the live feed, one new pool in sixty is above $100k "
            "at birth and the middle one is $3,900 — so the filter was "
            "not sorting by value at all, it was throwing away almost "
            "every launch before it had a chance to move. A young launch "
            "with real liquidity now gets in and is judged on what it is "
            "worth NOW. Genuine dust still does not.",
            "<b>Anything older than two hours was banned from a "
            "thirty-day radar.</b> The launch feed marks a token “stale” "
            "once it is no longer brand new, which is right for launch "
            "alerts and wrong here — the radar could only ever see two "
            "hours of the month it claims to watch. “Never a launch” and "
            "“nothing to buy” are still permanent.",
            "<b>Every sweep re-read the same newest 200 rows.</b> So the "
            "other twenty-nine days were never looked at, and a token "
            "that arrived while a sweep was running was never looked at "
            "once. The sweep now walks the whole window and starts over "
            "when it reaches the end.",
            "<b>The same was true one step later:</b> only the newest "
            "200 candidates were ever re-examined, so a backlog aged out "
            "after three days without being judged. Every candidate gets "
            "a turn now.",
            "<b>And the big one: a promotion did not actually watch "
            "anything.</b> The radar decided a token was worth watching, "
            "wrote that down, and stopped — the alerts for a whale "
            "buying in, a dormant wallet returning or a fresh wallet "
            "arriving all run off a different list, and nothing ever put "
            "the radar's picks on it. A promotion now opens a real watch "
            "in the home room and sends a card saying what earned it.",
        ],
    },
    {
        "version": "2026.09.25.329",
        "headline": "Opening one wallet was stopping everything else",
        "fixed": [
            "<b>A wallet page that showed grey bars for ever had not "
            "failed — it was still waiting.</b> Nothing set a time limit "
            "on a read, so a request the server never answered could "
            "never become an error, and the Retry button every other "
            "failure gets was unreachable for the one failure that needs "
            "it. A read that has not answered in 45 seconds now says so.",
            "<b>Why everything felt slow at once:</b> the whole bot "
            "shares one database connection, so a single slow query "
            "holds up every page, every background worker and every "
            "Telegram command behind it. One wallet page was issuing "
            "several reads that each walked the entire database.",
            "<b>The biggest one: “which chains has this wallet traded "
            "on”.</b> It is the one question that cannot name a chain, "
            "and every index started with the chain — so it read every "
            "trade on file, twice per page. It now goes straight to the "
            "wallet.",
            "<b>Reads that asked “is this wallet on either side of "
            "this” were re-written</b> so the database can use both "
            "sides at once. Measured on a copy of the store: the "
            "transfer list 188ms → 0.08ms, the relationship panel 96ms "
            "→ 1.5ms.",
            "<b>The database had never been asked to measure itself.</b> "
            "Nothing ever ran ANALYZE, so 181 indexes were being chosen "
            "between on fixed guesses rather than on what is actually in "
            "the file. It now measures itself on each deploy, bounded so "
            "the measurement itself stays cheap.",
            "<b>It was also reading a 5.4 GB file through a 2 MB "
            "cache</b>, the default, and sorting on disk. Both raised.",
        ],
    },
    {
        "version": "2026.09.25.328",
        "headline": "The radar warning was printing database columns at you",
        "fixed": [
            "<b>“no launch in the feed carries dev_pct”.</b> That is a "
            "database column name, in the one block that exists to keep "
            "those off the screen — and it blamed the launch feed for a "
            "number the feed has never carried: what the deployer holds "
            "is worked out here, from our own records. Every condition "
            "now says what is missing in words, and says how many "
            "launches it actually looked at rather than speaking for "
            "the whole feed.",
            "<b>“min buys” and “min sells” were never conditions.</b> A "
            "minimum of zero is skipped when filtering — “at least 0 "
            "buys” is true of everything — so those two could neither "
            "match nor fail, and were being listed as conditions that "
            "cannot match. They are no longer counted, listed, or swept "
            "on, and the count on the card now means the same thing the "
            "sweep means by it.",
            "<b>Three conditions could switch the radar off in total "
            "silence.</b> “Dev has not sold” and the three link "
            "toggles reject every launch when nothing has been read, "
            "exactly like the launchpad chip did — but the warning knew "
            "only about the launchpad one, so the rest found nothing "
            "and said nothing. All of them can be seen and set aside "
            "now.",
            "<b>Tokens already on your watchlist were being counted as "
            "ones you had just added</b>, under a heading whose own "
            "rows then read “already on the watchlist”. They are their "
            "own line now.",
            "<b>“Considering” counted contracts the radar was not "
            "considering.</b> One added by hand skips the filter on "
            "purpose, so it is listed as waiting rather than as "
            "something being weighed.",
            "<b>/watchlist printed RADAR_DISCOVERY at you</b> whenever "
            "a watch had no note on it yet, under a heading that said "
            "the radar had found it — including for the ones you added "
            "yourself.",
            "<b>A sweep that read nothing reported itself as a sweep "
            "that had never run</b>, which points at a dead worker when "
            "the real answer is an empty window.",
            "<b>A promotion that could not open a watch is no longer "
            "counted as one.</b> If the card says a token is being "
            "watched, /watchlist can show it.",
        ],
    },
    {
        "version": "2026.09.25.327",
        "headline": "/dexradar contradicted itself, and claimed your work as its own",
        "fixed": [
            "<b>“No filter is switched on” sat directly above the "
            "conditions that could not match.</b> The card asked the "
            "SAVED filters whether anything was on, while the sweep runs "
            "the one filter the Controls edit — so a radar that was "
            "running said it was looking for nothing. It now counts the "
            "conditions the sweep will actually test.",
            "<b>“Promoted to a watch — 18” was one find and seventeen "
            "contracts you typed in.</b> Those are two different claims "
            "and the card now keeps them apart: what the radar found, "
            "and what was added by hand, each under its own heading.",
            "<b>Three rows showed a cut-up contract address</b> where "
            "the token’s symbol was already on file — a hand-added "
            "contract carries no symbol, so the name is now looked up.",
            "<b>“Latest” meant most recently SEEN, not most recently "
            "promoted</b>, so a token that earned its watch today could "
            "sort below one that has earned nothing.",
            "<b>“max dev holds” and “min dev holds” are one missing "
            "column</b>, said once now instead of twice, and the warning "
            "says how many more were cut rather than stopping at three.",
            "<b>The card can say how big the last sweep was</b> — it was "
            "reading that off the saved copies, where it is always "
            "zero — and says plainly when conditions are set but no "
            "chain is switched on, which is the switch that stops "
            "everything.",
            "<b>The two funnel numbers are counts again</b>, not the "
            "length of the first page of results — and a contract the "
            "radar found AND you typed in is counted once, so the parts "
            "add up to the total.",
            "<b>A contract you put on the radar by hand was recorded as "
            "something the engine discovered.</b> The watch it opens now "
            "says who actually put it there, and /watchlist still shows "
            "it. It also takes its market reading from the sweep's "
            "record of the token rather than whichever row came back "
            "first, which often carried no market cap at all.",
        ],
    },
    {
        "version": "2026.09.25.326",
        "headline": "The radar was judging a launchpad chip against the wrong field",
        "fixed": [
            "<b>Picking a launchpad on the radar rejected almost "
            "everything.</b> It compared your choice against how the row "
            "ARRIVED — the words “geckoterminal/new_pools” — instead of "
            "the exchange the pool is actually on, which the feed has "
            "been recording all along. Reported as “tokens that are on a "
            "dex and meet the filters, yet are not here”.",
            "<b>A launch with no venue recorded now says that</b>, "
            "rather than being counted as the wrong venue — and the "
            "launchpad chip can be set aside like the other conditions "
            "when nothing in the window can answer it.",
            "<b>“94 market cap below floor” was really “94 we could "
            "never price”.</b> The summary chip was dropping the part of "
            "the reason that said so, which turned a failed reading into "
            "a measurement.",
        ],
    },
    {
        "version": "2026.09.25.325",
        "headline": "The last four, and the audit is closed",
        "fixed": [
            "<b>A column that sorts only the rows on screen now looks "
            "different from one the database orders</b> — before "
            "clicking, not after. Sorting a page of a hundred and "
            "sorting three thousand are different answers.",
            "<b>Two-up and four-up panels disagreed about when to stack</b>, "
            "by exactly the sidebar’s width — measured at 248 pixels. "
            "Both now size themselves by the space they are actually in.",
            "<b>The token list is read once per window instead of once "
            "per open tab</b>, and a manual price read refreshes it "
            "immediately rather than after the cache expires.",
        ],
    },
    {
        "version": "2026.09.25.324",
        "headline": "Controls that could not work, and blocks nobody drew",
        "fixed": [
            "<b>“Not configured” in a delivery dropdown always failed.</b> "
            "It is not a mode — it means no rule, so the family above it "
            "applies — and the function that clears one had never been "
            "called from anywhere.",
            "<b>The Wallets page’s opening view had no chain picker</b>, "
            "while its chain filter was being sent to the server. The "
            "only way to set it was to edit the URL.",
            "<b>A pause button in a group turned the room’s alerts off "
            "silently</b> — no redraw, no confirmation, nothing. It says "
            "what it did now.",
            "<b>The radar’s token-age row showed nothing selected while "
            "an age filter was in force</b>, including the one it ships "
            "with. An active range that is not one of the presets is "
            "shown rather than hidden.",
            "<b>Four more dead ends:</b> CaseLab’s Open reloaded the page "
            "you were on, an anomaly link could never appear because "
            "nothing writes what it points at, the sticky table header "
            "could never stick, and two form fields were unstyled white "
            "boxes in a dark panel.",
            "<b>A failed count rendered as a row of zeros</b> on the "
            "engine pages — exactly the “unknown is not zero” mistake.",
            "<b>A scan opened without a run showed a spinner forever.</b> "
            "Now it says no scan is chosen, and links back.",
            "<b>Three things the server was already computing are now on "
            "screen</b>: a scan’s actual entry evidence instead of a "
            "column of dashes, a user’s recorded activity beside their "
            "commands, and the room list that still answers when the "
            "database does not.",
        ],
    },
    {
        "version": "2026.09.25.323",
        "headline": "Two screens were answering one question differently",
        "fixed": [
            "<b>An alert measured by market cap alone counted as "
            "unmeasured</b> on the tiles while its own row showed an "
            "outcome — and clicking the tile returned a different set "
            "from the number on it. One definition of “measured” now, "
            "and all three agree.",
            "<b>Deployment and engine alerts said their intelligence "
            "snapshot “could not be written”.</b> They never have one, "
            "by design. The page now says which, instead of sending you "
            "after a fault that does not exist.",
            "<b>“Wallet quality” meant two different numbers</b> on the "
            "alert page and the wallet page — one is the score when it "
            "fired, the other is the score now. Both say so.",
            "<b>A launchpad could read green LIVE on one page and amber "
            "NOT DETECTED on the page you opened it from.</b> Same row, "
            "two copies of the mapping.",
            "<b>A token mirrored from your watchlist was shown as a "
            "radar find.</b> The radar never found it — and a real "
            "sighting now wins over the mirror.",
            "<b>Every funding row during a wallet’s quiet period read "
            "“out to”</b>, including the ones coming in, which named the "
            "wallet itself as the other party.",
            "<b>“Queue all N” queued the newest 1,000 runs</b>, not the "
            "N contracts on the button — so the oldest ones, the ones a "
            "re-scan is for, were left out.",
            "<b>Scan Intelligence counted assessments from rules it no "
            "longer applies</b>, so its tiles promised rows the table "
            "below could not show.",
        ],
    },
    {
        "version": "2026.09.25.322",
        "headline": "Five numbers were the size of a page, not the size of the set",
        "fixed": [
            "<b>A token with more than 300 observed wallets said 300, "
            "forever.</b> That is what the panel asked the server for, and "
            "it printed the answer’s length as the token’s wallet count.",
            "<b>“Observed wallets” on a token counted the same wallet "
            "once per alert</b> — and disagreed with the panel directly "
            "below it, which counts a different set. Both now say which "
            "set they mean.",
            "<b>Live Tokens could never show more than 200 watches</b>, "
            "and its Tracked capital was the sum of the first 200 rows "
            "presented as the sum of all of them. All four figures come "
            "from the server now.",
            "<b>A pattern’s Discovery and Holdout counts were “of the "
            "newest 200 observations”</b> — the numbers its whole "
            "anti-overfitting claim rests on. They cover the full ledger "
            "now, and the case list says it is a list.",
            "<b>“Written today” on the Database page covers 14 of the "
            "schema’s tables</b>, and now says so instead of reading as "
            "the whole database.",
        ],
    },
    {
        "version": "2026.09.25.321",
        "headline": "Pages were paying for work nobody could see",
        "fixed": [
            "<b>Operations rebuilt six health blocks it does not "
            "show</b>, every three minutes — each one already has its "
            "own page. What it was quietly holding back instead is now "
            "on screen: the list of things the system cannot fix by "
            "itself.",
            "<b>The Learning page can tell you whether its worker is "
            "running.</b> The server has been computing that all along; "
            "without it, a layer that has built all it can and one whose "
            "worker stopped a week ago look identical.",
            "<b>Investigations fetched every token’s ticker and printed "
            "the address.</b> It shows the ticker now, at no extra cost.",
            "<b>The home page’s wallet counts are one query instead of "
            "five</b>, and three of them can finally use an index — the "
            "bot count was reading the whole score table every time.",
            "<b>Four more pages stopped doing avoidable work</b>: the "
            "Discovery queue no longer ships sixty rows nothing renders, "
            "archetypes fetch their examples in one query rather than "
            "one each, the wallet export stopped binding ten thousand "
            "parameters into one statement, and the Performance matrix "
            "is bounded — and says so if the bound ever bites.",
        ],
    },
    {
        "version": "2026.09.25.320",
        "headline": "Four batch endpoints were being asked one question at a time",
        "fixed": [
            "<b>Wallets with more than a hundred holdings could never "
            "have a sold bag reconciled.</b> The balance read stopped at "
            "the first page and reported itself incomplete, which is the "
            "flag that lets the ledger say a position was closed. It "
            "follows the page now, and knows every token the wallet "
            "holds even when it shows only the largest.",
            "<b>Reading a wallet’s Solana history costs 40% fewer "
            "calls.</b> One signatures request now feeds five pages "
            "instead of one — on the same key the alert webhooks run on, "
            "which is the budget worth protecting.",
            "<b>A contract’s creator is remembered per contract.</b> It "
            "was cached under the batch it arrived in, so the answer was "
            "re-bought every time the same token came round.",
            "<b>The repair sweep sent one request per wallet to an "
            "endpoint that takes a list.</b> Twenty retries were twenty "
            "calls against the tier that rate-limited them in the first "
            "place.",
        ],
    },
    {
        "version": "2026.09.25.319",
        "headline": "Six clocks were running for things nobody was looking at",
        "fixed": [
            "<b>The wallets page opened four connections to draw "
            "four short lists.</b> Each strip above the table fetched "
            "its own ranking; they are one request now, and the page "
            "that does not show them asks for nothing.",
            "<b>Discovery watched an empty queue four times a "
            "minute.</b> It polls fast while something is actually "
            "scanning and slowly when nothing is — and pressing "
            "either queue button puts it straight back on the fast "
            "clock.",
            "<b>The Watchboard and the Watches page fetched the same "
            "list twice.</b> They spelled one path two ways, so walking "
            "between them re-downloaded rows the page was already "
            "holding.",
            "<b>Picking a different room on a token page "
            "re-downloaded the whole tracking form.</b> The intervals, "
            "events and thresholds do not depend on the room; they are "
            "read once now.",
            "<b>Two more polls slowed to what they measure</b> — the "
            "activity log no longer owns the fastest clock in the app, "
            "and the deployment rules panel stopped re-reading an "
            "unchanged policy document every three minutes.",
        ],
    },
    {
        "version": "2026.09.25.318",
        "headline": "The one card that answers Engine Health's question was missing",
        "fixed": [
            "<b>Engine Health never showed the worker’s "
            "heartbeat</b> — the thing that separates a quiet chain "
            "from a stopped worker, which is that page’s whole "
            "subject. The server has been computing it all along.",
            "<b>Four panels read fields no route sends.</b> "
            "“of N ever opened” with no N, the Spent figure "
            "with no unit (it is provider calls, not money), and two "
            "footnotes that rendered as nothing.",
            "<b>The Ops pipeline painted “Actually sent” red "
            "for a count it could not read.</b> On the page you open to "
            "find out whether something is broken, a failed read looked "
            "exactly like a failure.",
            "<b>The QA page said its buttons still work when they are "
            "refused.</b> They run the same audit behind the same flag, "
            "so they are disabled now, with the reason on them.",
        ],
    },
    {
        "version": "2026.09.25.317",
        "headline": "Fourteen places had their own word for a missing number",
        "fixed": [
            "<b>Pages were each choosing their own wording for an absent "
            "value again</b> — “none”, “not "
            "read”, “not scored”, “not "
            "judged” — so one surface said one thing and the "
            "next said another about the same blank. They all use the "
            "shared vocabulary now, and a test bans the old spellings "
            "across every page so the next one fails before it ships.",
            "<b>The quick-view drawers carried six of them</b>, on the "
            "one component whose own note promises it cannot disagree "
            "with the page it was opened from.",
        ],
    },
    {
        "version": "2026.09.25.316",
        "headline": "The dashboard linked to different explorers from the bot",
        "fixed": [
            "<b>Every explorer link on the dashboard came from a second "
            "table that disagreed with the bot’s.</b> Solscan where "
            "the bot links to GMGN, Blockscout where it links to Etherscan "
            "and Basescan — and no Robinhood row at all, so a "
            "Robinhood address or transaction had no link anywhere. The "
            "page reads the bot’s own registry now, with the old "
            "table kept only as a fallback so a link never disappears "
            "while that is loading.",
        ],
    },
    {
        "version": "2026.09.25.315",
        "headline": "Wallet Alerts counted alerts it says live on other pages",
        "fixed": [
            "<b>The Wallet Alerts page listed and counted deployment and "
            "autonomous alerts too</b>, under a note saying every row was "
            "a wallet alert — and a subtitle saying those two live "
            "elsewhere. They still have their own pages, and asking for "
            "one by type still works.",
            "<b>Two stored scans forty seconds apart read as “too "
            "close together” on the day and as comparable the next "
            "morning.</b> The gap was measured from NOW rather than "
            "between the two scans, so the same pair of rows got a "
            "different verdict depending on when you looked.",
            "<b>The Assessment Outcomes tiles pooled every version, on a "
            "page whose own tile says versions are never pooled.</b> They "
            "now count the version and horizon the page is about.",
            "<b>“over 0 scans” when the scan count is "
            "unknown.</b> Unknown is not zero, which is the whole subject "
            "of that page.",
        ],
        "changed": [
            "<b>Four indexes that every query was scanning without.</b> "
            "The positions table had nothing covering a token lookup or "
            "the ranking windows, and the users table had no index at all "
            "while the Users page orders the whole of it.",
        ],
    },
    {
        "version": "2026.09.25.314",
        "headline": "The Learning page denied having a status its own button creates",
        "fixed": [
            "<b>“There is no ACTIVE status in this layer” sat a "
            "few hundred pixels from a button whose confirmation reads "
            "“the model becomes ACTIVE at the ACTIVE_SHADOW "
            "stage”.</b> It now says what ACTIVE means here, and "
            "keeps the reassurance it was written for: no alert reads a "
            "prediction from this layer.",
            "<b>Examples from a holder scan were labelled “From "
            "everything observed”</b> — which describes a "
            "different population entirely.",
            "<b>Four dataset counts were hard-coded dashes.</b> The "
            "TIME and ENTITY train and validation figures are columns, "
            "written when the wall is built and returned by the same "
            "route the page was already reading.",
            "<b>Axis Validation rendered a blank page for a horizon with "
            "no evaluations</b> — no panels and no sentence.",
            "<b>A fault in the promotion gate blanked the whole model "
            "page</b> instead of the one panel, because the fallback "
            "omitted three fields the page reads.",
            "<b>The promotion queue re-hashed every dataset once per "
            "candidate</b>, for up to a hundred candidates, twice a "
            "minute.",
            "<b>The model comparison picker kept its own copy of the "
            "five targets</b>, which stops matching the day one is added.",
        ],
    },
    {
        "version": "2026.09.25.313",
        "headline": "The Excluded tab showed the previous tab's numbers",
        "fixed": [
            "<b>Switching a scan’s scope kept the last scope’s "
            "figures.</b> The category tiles and the “Top "
            "wallets” count only come back on one scope, and the "
            "page held the old ones rather than clearing them — so "
            "Excluded showed qualified’s numbers over a table of "
            "excluded rows.",
            "<b>Six of the seven ways to sort a scan were unreachable.</b> "
            "All of them work; the page pinned one and offered no control, "
            "so the rest needed a hand-edited URL.",
            "<b>The Excluded tab printed raw codes.</b> The server sends "
            "“Centralised exchange or custodian” and the page "
            "fetched it and rendered CEX, with one underscore replaced "
            "— so NO_PRICED_HOLDING read as “no_priced "
            "holding”.",
            "<b>Export on Deployment Intel downloaded the wrong list</b> "
            "from two of its five tabs.",
            "<b>The Candidates threshold bar vanished when the queue was "
            "empty</b> — exactly when somebody is asking what it "
            "takes to be recommended.",
        ],
    },
    {
        "version": "2026.09.25.312",
        "headline": "The Command Centre's numbers were being rendered at half size",
        "fixed": [
            "<b>The six headline numbers rendered at 15px, not 32.</b> "
            "Four class names are each defined twice in the stylesheet "
            "— once for the Command Centre and again, further down, "
            "for a compact strip on another page — and the later one "
            "wins everywhere. Measured in a browser, not read.",
            "<b>Every chain and status pill looked clickable.</b> The same "
            "duplicate-class fault: a button style landed on the labels.",
            "<b>Choosing a radar filter chip showed nothing selected.</b> "
            "The filter changed and the page did not say which option you "
            "had picked.",
            "<b>The market-cap band buttons were squeezed to one "
            "line’s height</b> while holding two.",
            "<b>Three class names were used eleven times and defined "
            "nowhere.</b> A wallet over its chain pill rendered side by "
            "side, a toolbar had no spacing, and the Case Lab import box "
            "was a white serif box in a dark panel.",
            "<b>The phone layout rules for the hero were being overridden "
            "too</b>, by the same duplicates.",
        ],
    },
    {
        "version": "2026.09.25.311",
        "headline": "A button that did the opposite, and four guards that could never fire",
        "fixed": [
            "<b>“Include acknowledged” on Incidents hid the "
            "acknowledged rows.</b> It narrowed the list to detected only "
            "— and there was no way to ask for every state at all.",
            "<b>The control room’s “could not be read” "
            "banner could never appear.</b> The route said everything was "
            "current whatever had answered, so a store that said nothing "
            "rendered as an engine with nothing to report.",
            "<b>Three banners for “a state we do not recognise” "
            "were wired to keys no route sent.</b> A new state would have "
            "shown up as a chip nobody could explain, with nothing naming "
            "it — the exact thing those banners exist to prevent.",
            "<b>Engine Health said “every watcher is in a working "
            "state” when the watcher table had not answered</b>, and "
            "“no event arrived in the last hour” when the "
            "event table had not either.",
            "<b>Clicking an event state chip zeroed the other two.</b> The "
            "chips were counted with the filter they set, so the chips "
            "that say where the rest of the events went were emptied by "
            "looking at one of them.",
            "<b>Picking a chain on the Watchers page hid the watchers "
            "covering it.</b> A chain-wide watcher has no chain, because "
            "it covers every one.",
            "<b>“Not handed over” subtracted two different "
            "questions.</b> Two routes, two filters, and only one of them "
            "took the time window. It is counted over one set now.",
        ],
    },
    {
        "version": "2026.09.25.310",
        "headline": "A store that was down read as a store with nothing in it",
        "fixed": [
            "<b>Every page turned a refused read into a finding.</b> The "
            "services answer a read they could not make with a reason and "
            "a 200, and the panel that renders them saw a successful "
            "response with no rows — so a store that was DOWN "
            "rendered as “no wallet is smart”, "
            "“nothing recorded yet”, “this table is "
            "empty”. It says what went wrong, with a retry.",
            "<b>The Coverage page claimed every table was empty when it "
            "could not read them.</b> On the one page whose job is to say "
            "which tables are empty.",
            "<b>The pattern list’s chain filter hid patterns that "
            "apply to that chain.</b> A pattern with no chain applies "
            "everywhere — the engine has always known that and the "
            "list did not, so what a person reviewed disagreed with what "
            "the engine acts on.",
            "<b>A scored wallet with no registry row had no chain</b>, so "
            "it rendered unclickable beside the score it was listed for.",
            "<b>Helius reported no calls and no quota</b> on the page "
            "whose columns are calls and quota — the one provider "
            "this bot actually meters.",
            "<b>Coverage named one writer for wallet relationships</b> "
            "and there are two; the missing one is the half that runs on "
            "EVM.",
        ],
    },
    {
        "version": "2026.09.25.309",
        "headline": "The API usage page was counting the wrong calls",
        "fixed": [
            "<b>Every market read was counted twice, and credited to the "
            "wrong index.</b> Two callers recorded a read as "
            "“dexscreener” on top of the record the read "
            "already makes against whichever index actually answered.",
            "<b>Three functions asked Jupiter the same question.</b> A "
            "scan made three identical requests for one mint and recorded "
            "one of them, so the page showed a third of Jupiter’s "
            "real traffic. One request now, shared and recorded.",
            "<b>The Providers page listed the wrong eight.</b> It showed "
            "the providers that need a key — five of them with no "
            "traffic at all — and omitted every free index the bot "
            "actually spends its calls on.",
            "<b>A rate limit was always a thirty-second wait</b>, even "
            "when the provider asked for five. On a free tier that is "
            "twenty-five seconds of budget spent waiting for permission "
            "already granted.",
            "<b>DexScreener only backed off on a polite refusal.</b> A "
            "403 or a 5xx — the two shapes an outage actually takes "
            "— were retried at full speed by every caller.",
            "<b>Seven Nansen endpoints were listed as “in "
            "use” with nothing calling them.</b> Registered and "
            "called are different facts, and the page says both now.",
        ],
    },
    {
        "version": "2026.09.25.308",
        "headline": "A scan you were refused still cost you one",
        "fixed": [
            "<b>/scan charged a daily scan before finding out one was "
            "already running.</b> Asking twice in a row cost one of the "
            "day’s twenty and returned a refusal — and the "
            "“cancel it and scan this” button on that refusal "
            "ran a full scan with no charge at all.",
            "<b>/dexradar could never show its “Filters that cannot "
            "match” warning.</b> The card can print it and the "
            "command never gathered it — so a radar silenced by a "
            "condition the launch feed cannot answer reported nothing and "
            "said nothing about why. That is the play that was missed, in "
            "the Telegram card.",
            "<b>/status and /settings printed different minimums for the "
            "same room.</b> /status showed the global default while "
            "/settings showed what this chat had set. And its "
            "“Tracking N” counted the old system registry, not "
            "your own list — both are shown now, each named.",
            "<b>The Wallet Alpha card turned an unreadable count into "
            "0.</b> Three lines under a promise that it would not.",
        ],
        "changed": [
            "<b>Four clocks that were running for panels nobody was "
            "looking at.</b> The Watches page polled both of its lists on "
            "all three tabs; the deployment funnel polled every thirty "
            "seconds on five tabs for a panel folded shut; the wallet "
            "page kept a timer that ignored Pause, the speed control and "
            "the hidden-tab slowdown; and the wallet search box sent a "
            "query per keystroke — 44 of them for one Solana "
            "address.",
            "<b>The deployment funnel now reads the chain filter.</b> The "
            "one panel whose job is to explain why the table is short was "
            "describing every chain.",
        ],
    },
    {
        "version": "2026.09.25.307",
        "headline": "One page was describing two chains, and four tabs could never fill",
        "fixed": [
            "<b>The chain tab did not reach every panel.</b> On Alerts it "
            "narrowed the table and the tiles and left “Alerts per "
            "day” and “Signal performance” showing every "
            "chain; on Performance it narrowed the alert list and left the "
            "matrix above it unfiltered.",
            "<b>Four of the six outcome horizons are never sampled.</b> "
            "Only 1h and 24h are scheduled — a cut made when every "
            "alert cost six market reads — so four tabs and every "
            "outcome filter under them returned nothing, and an "
            "alert’s own page printed four bare dashes for them. The "
            "unscheduled ones are disabled now, with the reason.",
            "<b>The “Smart money” filter hid itself when it had "
            "rows.</b> It filters on a per-alert counter and the option "
            "was shown only if an alert type was literally named smart "
            "money.",
            "<b>A deployment’s own page described its four verdicts "
            "in different words from every list.</b> Grey prose where the "
            "list showed a red badge — on the page somebody opens to "
            "settle the question. Both quick views had the same fault.",
            "<b>A chain that cannot answer was being shown as a gap.</b> "
            "BNB and Robinhood have no portfolio source, so a blank worth "
            "there is a limit, not something to go and fill. Only the "
            "rankings knew that; now every surface does.",
            "<b>Two more private words for “no value”.</b> A "
            "score meter invented “not judged” beside a dash "
            "for the same number, and UNSUPPORTED rendered as "
            "“n/a here”, which reads as a different state "
            "entirely.",
        ],
    },
    {
        "version": "2026.09.25.306",
        "headline": "A bound you cleared came back, and a save that failed said nothing",
        "fixed": [
            "<b>Emptying a filter box and saving put the old number "
            "back.</b> Every bound was saved with “keep whatever is "
            "there if this one is blank”, which is right for a field "
            "the save never mentions and wrong for one you just cleared "
            "— the two look identical. The only way to drop a "
            "minimum was to type one you did not want.",
            "<b>Apply did nothing, silently, when there was no active "
            "filter</b> — and closed the modal anyway, which looks "
            "exactly like having applied it. <b>Save preset</b> selected "
            "the new name before the request came back, so a refused save "
            "left a preset that does not exist looking saved.",
            "<b>The holder table was not sorted by worth.</b> It read a "
            "key the scan writer has never stored, so the number was "
            "always zero and the order quietly fell back to share of "
            "supply — the ordering the code says is wrong.",
            "<b>The Trades tab printed a page size as the token’s "
            "trade count</b>, and the Alerts tab said “every alert "
            "on this contract” over the newest sixty.",
            "<b>“MC when radar saw it” was an FDV</b> on every "
            "swept token — sitting beside a tile labelling the same "
            "figure FDV.",
            "<b>Every deployer that was scored but never alerted on read "
            "“not scored”.</b> The column asked the alert "
            "join; the score is on the deployment.",
            "<b>The deployment detail page had no ticker.</b> Clicking "
            "$SOME in the list opened a header reading "
            "“Deployment”.",
            "<b>The Tokens tiles dropped the chain they counted on.</b> "
            "Clicking a number taken on Solana opened an every-chain list "
            "with a bigger one. And “Watching” linked to a "
            "list built from alerts, which cannot contain a watched token "
            "that has never alerted.",
        ],
    },
    {
        "version": "2026.09.25.305",
        "headline": "Twelve scores read from the empty half of two stores",
        "changed": [
            '<b>A wallet’s twelve behaviour scores were being read from the empty half of two stores.</b> Nothing has ever written them to <code>wallet_scores</code> — the profiler writes them to the profile document, which is where the Telegram card has been reading them all along. The wallet page and the comparison both read the profile now, with the table behind it, and each score says which answered.',
            '<b>Changing a sort or a horizon no longer leaves you on the old page.</b> Three lists reset the page and the sort in the same tick, and the second write started from the stale URL, so the reset was dropped every time.',
            '<b>The dormant Class filter stopped erasing its own options.</b> It was built from the rows currently shown, so picking a class left that class as the only choice. And “unknown” now matches the unclassified rows it was counting — it could never match one before.',
            '<b>“Best early buyers” said median and computed an average.</b> Said on three surfaces. The number was right; the word was not.',
            '<b>“Best smart money” says why it is empty.</b> Nothing writes that score yet, and the page was blaming the wallets for it.',
        ],
    },
    {
        "version": "2026.09.25.304",
        "headline": "Filters that cannot agree, and numbers that were not about their label",
        "changed": [
            '<b>Filters that cannot agree now say so.</b> On Activity, picking a provider or “problems only” silently killed event types that were still offered — the list came back empty and read as a quiet day. Those options are disabled now, with the reason on them. Same on Alpha: a signal or wealth floor rules out three of the six types.',
            '<b>“Biggest buy” sorted the newest eighty rows, not the biggest.</b> Every query behind the feed ends in a limit, so sorting in the browser reordered rows the server had already cut. The sort goes to the database now.',
            '<b>The Provider problems panel ignored every filter above it.</b> A fixed global day, every provider, under a chip saying 1H and a chip naming one provider.',
            '<b>The Command Centre stopped counting what it does not show.</b> Every refresh ran a count per field — including every row in the trades table — for numbers no widget renders, and fetched the watch counts twice.',
        ],
        "fixed": [
            '<b>“Interesting wallets” could never say more than 5.</b> The tile counted a list the server caps at five, so the number on the home screen was a page size.',
            '<b>The risk badge said “nothing flagged” on rows that had flags.</b> The home page never passed them, and “not fetched” was being read as “none found”.',
            '<b>“Stale readings” on the Watchboard counted three different states.</b> It now says how many are old, how many are current but incomplete, and how many were never read.',
        ],
    },
    {
        "version": "2026.09.25.303",
        "headline": "Nine reads that could not use an index",
        "changed": [
            '<b>A wallet’s quality score meant two different things.</b> The Telegram card and the dashboard column shared a heading and not a definition — the card weighed smart money, trader, a measured win rate and automation; the page printed the smart-money score alone. One function now, and the page says why it is blank when it is.',
            '<b>Dormant, the records table and the Suggested tab stopped doing the same work three times.</b> One request for the dormant list ran the same nine-table join four times; a records page rebuilt a ledger per wallet for up to 500 wallets; showing five suggestions read every scored wallet in the store. All three are measured, not guessed.',
            '<b>History reads are budgeted at the priority they were asked at.</b> An investigation you started was charged as a background crawl — so it was refused once a daily quota neared the reserve kept for exactly that — while the background crawl spent the reserve on Zerion.',
            '<b>Six radar reads now use their indexes.</b> They asked by token alone while every index on those tables leads with the chain, so each one scanned a whole table — including the largest the bot has — to answer a question about two hundred tokens.',
        ],
    },
    {
        "version": "2026.09.25.302",
        "headline": "Four pages were reading tables nothing writes",
        "added": [
            '<b>Eleven commands Discord was missing.</b> <code>/price</code>, <code>/holders</code>, <code>/bundle</code>, <code>/cluster</code>, <code>/walletalpha</code>, <code>/trackedwallets</code>, <code>/dailyreport</code>, <code>/dexradar</code>, and <code>/flag</code> · <code>/unflag</code> · <code>/flaglist</code> — a Discord room could read labels it had no way to set.',
        ],
        "fixed": [
            '<b>Your own page said you had run zero scans.</b> Every surface that counted scans — your user page, the stats panel, the Live Activity feed — read a table that has had no writer since September. The scan ledger was right beside it the whole time. The dead table and its dead writer are gone, so nothing can read them again.',
            '<b>Pattern Candidates could not reach its own last page.</b> It fetched 50 rows for each of three statuses and sliced the merged list, so anything past row 150 was a blank table under a pager that said there were hundreds — and before that, the order was wrong.',
            '<b>Discord offered three commands that did nothing.</b> /audit, /tier and /id were accepted, autocompleted, and silently ignored; /add’s dropdown offered two tier values the bot refuses. A test now checks every Discord command against the router.',
            '<b>/scan was the last thing still asking one price index.</b> A DexScreener refusal meant a scan card with no market section at all, while two other indexes could have answered.',
        ],
    },
    {
        "version": "2026.09.25.301",
        "headline": "A condition the feed cannot answer no longer mutes the radar",
        "fixed": [
            "<b>A holder floor was rejecting every single launch.</b> "
            "The launch feed carries no holder counts, so "
            "<b>min holders 100</b> refused all 202 pools on its own — "
            "and <b>dev holds</b> did the same. The radar has been "
            "structurally blind for as long as those were set. They "
            "are now <b>set aside by default</b>, said out loud at the "
            "top of the page, with a button to apply them anyway. "
            "Warning and offering was not enough: a button nobody "
            "reads costs plays.",
            "<b>The market cap filter was filtering FDV.</b> The "
            "launch feed reports fully-diluted value, not market cap, "
            "and the control said “Market cap” — so a "
            "ceiling set against one was applied to the other. It is "
            "labelled <b>FDV at detection</b> now.",
            "<b>A scan now stores the holder count it just read.</b> "
            "It was keeping it only on the run, so a scanned token "
            "still showed “no holder audit has been run” and "
            "the scan button could not fill the column it promised.",
        ],
        "added": [
            "<b>Watched tokens are judged against your presets.</b> "
            "They sit outside the scan window, so the page could only "
            "say “not judged”; Refresh now tells you which of "
            "them still qualify.",
            "<b><code>/testalert</code></b> sends a sample alert card "
            "to the chat you type it in — the real renderer, marked "
            "SAMPLE, admins only.",
        ],
    },
    {
        "version": "2026.09.25.300",
        "headline": "Holders can be filled now, not just apologised for",
        "fixed": [
            "<b>Holders cannot come from any sweep</b> — no price "
            "index this bot reads reports one, so the watch sweep had "
            "been passing a field that is never there and writing "
            "nothing, while looking like it kept holder counts fresh. "
            "A holder list costs one read per token, which is exactly "
            "the spray the funnel avoids.",
            "<b>So the empty column now offers the scan that fills "
            "it.</b> One button queues the rows that need one, through "
            "the queue that already runs them one at a time — and "
            "it says how long that will take rather than leaving you "
            "to refresh.",
            "<b>The blank-column note stopped naming a column the "
            "table no longer has.</b>",
        ],
        "known": [
            "<b>Dev</b> stays blank until the bot has seen a deployer "
            "trade. It is not a reading that can be fetched — it is "
            "something that either happened or did not.",
        ],
    },
    {
        "version": "2026.09.25.299",
        "headline": "The watched rows were never empty — nobody read them",
        "fixed": [
            "<b>Thirteen of fifteen watched tokens showed a row of "
            "dashes.</b> Market cap, liquidity, age and holders, blank "
            "for tokens the bot has been measuring for days — "
            "because the merged row was built with every field empty. "
            "“Don’t invent data” taken so far it threw away "
            "data already written. Every figure comes from the watch "
            "itself now, or the newest stored reading, and stays blank "
            "only where nothing was ever measured.",
            "<b>A band could say 1 and open a list of 16.</b> A "
            "watched token with no size reading was being treated as "
            "“unpriced” — but “nothing could price "
            "it” and “this scan never looked at it” are "
            "different facts. Those sit outside every band now, and "
            "the page says how many rather than letting them vanish.",
            "<b>The band note described a different list from the "
            "rows beneath it</b> — “1 shown of 40 considered, 30 "
            "did not match” — and its <b>show why</b> button "
            "could do nothing. Every number comes from the same pass "
            "that builds the table.",
            "<b>An empty table blamed your filter whatever had "
            "emptied it</b>, pointing at a checkbox that could not "
            "help. It names the band, or the view, or the filter — "
            "whichever it actually was.",
        ],
    },
    {
        "version": "2026.09.25.298",
        "headline": "One list on the radar, not two that overlap",
        "changed": [
            "<b>The watch list and the token list were the same "
            "tokens, twice.</b> A token can be watched AND on the "
            "radar — two of them were in both panels — and "
            "nothing on the screen said those were the same rows. They "
            "are one table now, with <b>Watching</b> as a column.",
            "<b>Three views of that one list:</b> All, Watching, and "
            "Matches filter — so the old panel is still a click "
            "away, and the view travels in the link.",
            "<b>Remove is on every row</b>, including the watched "
            "ones.",
            "<b>A watched token is never hidden by “show what "
            "failed”.</b> It is in the list because you are "
            "watching it, not because it cleared a bar. One the "
            "scanner never judged says so, instead of looking "
            "rejected.",
        ],
    },
    {
        "version": "2026.09.25.297",
        "headline": "Remove a token, see whether your watches qualify, and bands that add up",
        "added": [
            "<b>A Remove button on every token.</b> It takes the token "
            "off the radar’s own list and nothing else — it asks "
            "first, and the question says what it will not do: a "
            "launch the feed caught comes back on the next sweep, and "
            "any watch on it keeps running.",
            "<b>The watch list says whether each token meets your "
            "filter.</b> Fifteen watched tokens sat above a table "
            "reading “none of the 202 met your conditions” and "
            "said nothing about themselves. One that the scanner never "
            "judged says that, rather than reading as a failure.",
        ],
        "fixed": [
            "<b>A band could read “1 / 70” and open showing “0 "
            "of 69”.</b> Letting a hand-picked token ignore the "
            "$100k floor put it under the lowest band’s range while "
            "still being counted in it. Those get their own <b>under "
            "100k</b> band, which appears only when something is in "
            "it.",
            "<b>The diagnosis and the way out no longer vanish when a "
            "couple of tokens slip through.</b> Both were shown only "
            "when nothing qualified, so two survivors out of two "
            "hundred hid the explanation while the same conditions "
            "went on rejecting everything else.",
            "<b>The market cap box showed 15,000 beside a note saying "
            "nothing under 100,000 is read.</b> It shows the figure "
            "actually in force now.",
        ],
    },
    {
        "version": "2026.09.25.296",
        "headline": "A token you type in now appears on the radar",
        "fixed": [
            "<b>“Put a token on the radar” put it somewhere the "
            "radar does not look.</b> The box wrote to one table and "
            "the scanner reads another, so a contract you typed in "
            "could never show up — and the form said it had worked.",
            "<b>It skips the filter and the $100k floor, as it always "
            "said it would.</b> Those exist to keep the sweep cheap; "
            "neither is a reason to hide a contract you asked for by "
            "name. The row says <b>✓ by hand</b> rather than a bare "
            "tick, so it is never mistaken for one that met your "
            "conditions.",
            "<b>No market cap is invented for it.</b> A token the "
            "launch feed never caught has no reading, and the row "
            "shows that honestly until one is taken — watch it, or "
            "open it and press Read now.",
        ],
    },
    {
        "version": "2026.09.25.295",
        "headline": "The size chips actually look like something now",
        "changed": [
            "<b>Each chip’s number now sits over its label instead "
            "of beside the empty half of it.</b> Left-aligned inside a "
            "fixed width, the count floated at the top-left with dead "
            "space next to it and a wider label underneath — two "
            "unrelated items per chip, six across. They are centred, "
            "tighter, aligned, with the considered total subdued and "
            "an empty band’s figure dimmed so a row of them reads "
            "as empty at a glance.",
            "<b>Ranges use a proper en dash</b> — a hyphen between "
            "two numbers reads as a minus sign.",
            "<b>The button in the warning wears the warning’s own "
            "colour</b> rather than the app’s blue, which on that "
            "background was a clash and not an emphasis.",
        ],
    },
    {
        "version": "2026.09.25.294",
        "headline": "When nothing qualifies, the radar says what stopped it",
        "changed": [
            "<b>A board with nothing on it now shows the reasons, "
            "ranked, with counts</b> — “9 thin liquidity · 5 "
            "too few holders · 3 market cap below floor”. Those "
            "counts were always being worked out and were hidden "
            "behind a checkbox, below the table, which is exactly "
            "where they are no use. They replace the paragraph of "
            "explanation that used to sit there.",
            "<b>Conditions are named in words, not column names.</b> "
            "The page was offering to “judge without max_dev_pct, "
            "min_dev_pct, min_holders” at somebody who just wanted "
            "to see plays.",
        ],
        "fixed": [
            "<b>Setting those conditions aside used to hide its own "
            "notice the moment it worked</b> — and with it the only "
            "way to put them back. A filter quietly running with less "
            "than you set is the one thing that control must never be.",
        ],
    },
    {
        "version": "2026.09.25.293",
        "headline": "One blind condition no longer empties the board",
        "fixed": [
            "<b>A radar judging 200 launches and qualifying none was "
            "not broken — it was holding one condition the launch "
            "feed cannot answer.</b> A holder floor against a feed that "
            "carries no holder counts rejects every single row, "
            "correctly, because unknown is not zero. The page warned "
            "about it and offered nothing to do, so the board just "
            "looked dead.",
            "<b>The warning is now a button.</b> “Judge without "
            "min_holders” sets aside only the conditions this "
            "universe cannot answer, leaves the rest of your filter "
            "biting, and changes nothing you saved — one click back "
            "to put it in force again. Never automatic: dropping a "
            "condition you set, silently, is how a filter stops being "
            "worth trusting.",
            "<b>The size chips read as a ratio again.</b> The count, "
            "the total and the label were stacking into three lines, "
            "which is what made the strip look broken.",
        ],
    },
    {
        "version": "2026.09.25.292",
        "headline": "The band you press is the number you get",
        "fixed": [
            "<b>The list no longer contradicts your own filter.</b> "
            "Yesterday’s fix let a band show the rejected tokens it "
            "had counted, and the next thing that happened was “I "
            "put liquidity minimum 5000, yet there are plays with liq "
            "4k”. Fair — those rows were correctly marked "
            "<i>thin liquidity</i>, but a list that disagrees with the "
            "filter which produced it is worse than the dead end it "
            "replaced.",
            "<b>Each band now shows two numbers: how many match, and "
            "how many were looked at.</b> One number could not answer "
            "both complaints; two can. The big figure is what pressing "
            "it shows, so the count you click is the count you get, "
            "and the ones that failed are a labelled click away rather "
            "than mixed in unasked.",
            "<b>A band where nothing matches says so</b> instead of "
            "opening an empty table — “0 shown of 3 considered, "
            "3 did not match your filter”, with a button to see "
            "why.",
            "<b>Holders, Dev and Status explain themselves.</b> Three "
            "columns of dashes read as broken; they are blank because "
            "those facts come from work the bot does to a token after "
            "it has a reason to. One line under the table now says "
            "which are empty and why, and only when they are empty on "
            "every row.",
        ],
    },
    {
        "version": "2026.09.25.291",
        "headline": "The size bands open now",
        "fixed": [
            "<b>Pressing a market-cap band did nothing you could "
            "see.</b> The bands count every token <i>considered</i> — "
            "that is the point of them, since a breakdown of only the "
            "survivors can never show a filter aimed at an empty band "
            "— but the list below shows only what <i>qualified</i>. "
            "So “unpriced · 3” filtered a list holding none "
            "of those three, and the screen stayed put. Reported as "
            "“I am just looking at numbers but not able to access "
            "them”.",
            "<b>A band now shows the tokens it counted</b>, rejected "
            "ones included, each with the reason it did not qualify. "
            "A line underneath says how many of them match your "
            "filter, so the two numbers no longer look like they "
            "disagree.",
            "<b>And it takes you to the list.</b> The watching panel "
            "sits between the bands and the table, so even a working "
            "filter was changing something off the bottom of the "
            "screen.",
        ],
    },
    {
        "version": "2026.09.25.290",
        "headline": "A tile now counts what pressing it shows",
        "fixed": [
            "<b>The Positive and Unmeasured tiles counted a different "
            "set from the list they open.</b> The tiles read the best "
            "outcome at <i>any</i> horizon; pressing one filters at "
            "the horizon you picked — so a token that was flat at "
            "1h and ran at 24h was counted by one and not the other, "
            "and nothing on the page explained the gap because "
            "neither number was wrong on its own.",
            "<b>“Market cap since sampling began” showed the "
            "newest 200 readings.</b> With more than that stored, the "
            "ALL range quietly meant “the most recent 200” and "
            "the earliest history the title promises was never "
            "fetched. It now says which it is showing.",
        ],
    },
    {
        "version": "2026.09.25.289",
        "headline": "A floor is not a total, and a widget keeps its page's window",
        "fixed": [
            "<b>Four wallet lists printed “at least $X” as "
            "though it were the whole sum.</b> A worth we could only "
            "partly price looked exactly like a settled total. One "
            "renderer now marks a floor with ≥ wherever worth "
            "appears — and the comment claiming every list already "
            "did this, which is most of why four of them did not, is "
            "gone.",
            "<b>“Live alerts” on the home page had no time "
            "window</b> while the heading above it said “last "
            "24h” and the count beside it really was 24h. On a "
            "quiet day it listed last week next to a tile reading 0.",
            "<b>“Recent launches” could read empty under a "
            "stat counting thousands.</b> It asked for an unfiltered "
            "page and sieved it in the browser, so once unattributed "
            "launches outnumbered the page there was nothing left to "
            "show.",
        ],
    },
    {
        "version": "2026.09.25.288",
        "headline": "Numbers that disagreed with each other on the same screen",
        "fixed": [
            "<b>The Command Centre could say HEALTHY while the status "
            "bar said DEGRADED</b>, a few pixels apart and from the "
            "same counters — the header was judging on five "
            "inputs and the status bar on seven, and the two missing "
            "ones are what decide whether market data is in trouble. "
            "One assembly, read by both.",
            "<b>A scan comparison could never report “worth "
            "up”.</b> Holder rows are tidied once when stored and "
            "tidied again when compared, and the second pass looked "
            "for the untidied field names — so every stored "
            "holder’s worth and share came back empty.",
            "<b>A count that could not be read printed as zero</b> on "
            "every pattern status tile, which is a confident claim "
            "about a store that did not answer.",
            "<b>Two figures on a user’s page were page sizes.</b> "
            "“Scans” and “Watches started” counted the "
            "rows on screen, both capped at 40 — so a heavy user "
            "read exactly 40 and 40 forever, over a period that did "
            "not match the rest of the page either.",
            "<b>A token read with liquidity but no market cap was "
            "called LIVE</b> on a page whose headline number is the "
            "market cap. Freshness comes from the one place that "
            "weighs what a reading actually carried.",
        ],
    },
    {
        "version": "2026.09.25.287",
        "headline": "Six controls that could not change the answer",
        "fixed": [
            "<b>The three automation filters never filtered "
            "anything.</b> AUTOMATED, “show bots” and "
            "“Bot ≤” all read a score nothing writes — "
            "while the note beside them claimed wallets scoring 60+ "
            "were hidden. They are switched off with the reason now, "
            "and come back by themselves the day a scorer lands.",
            "<b>Two of the four “Data quality” options matched "
            "nothing.</b> The column shows one of two fields and the "
            "filter only ever read the first, so <b>Verified</b> and "
            "<b>Insufficient</b> returned nothing whatever was in the "
            "table.",
            "<b>The window tabs did nothing on the DCA ranking.</b> "
            "Every other ranking applies the cutoff; that one built "
            "its query and never looked at it, so 7D and 1Y gave the "
            "same rows.",
            "<b>“Include partial periods” changed the screen "
            "and not the export</b>, so the file quietly disagreed "
            "with the page it came from.",
            "<b>Enable tracking could never save on a token that was "
            "not already watched</b> — the room picker only "
            "appeared once there were two rooms to pick, and an "
            "untracked token has none.",
            "<b>The pattern list’s empty state offered two dead "
            "links</b>, at the one moment somebody needs a way "
            "forward.",
        ],
    },
    {
        "version": "2026.09.25.286",
        "headline": "Work that grew with the rows now happens once",
        "fixed": [
            "<b>The radar asked the database two questions per token.</b> "
            "A 500-row scan was a thousand round trips, on a panel the "
            "browser polls. Both reads happen once for the whole page "
            "now — measured: 12 rows and 30 rows cost the same "
            "number of queries.",
            "<b>A token’s wallet export ran one query per wallet, up "
            "to five thousand of them</b>, in a module whose own note "
            "says these are fetched in bulk.",
            "<b>Six indexes that were not there.</b> The activity feed "
            "and the Command Centre both sort by columns nothing "
            "indexed, so the two busiest reads in the product sorted a "
            "whole table to show twenty rows.",
            "<b>A cold Top Wallets cache rebuilt once per concurrent "
            "reader.</b> The lock was released before the build, and "
            "the build replays a ledger for two hundred wallets.",
            "<b>The “alerted” deployer count ignored the time "
            "window</b> while sitting in a row of windowed figures — "
            "so a quiet day could read “412 alerted · 9 "
            "deployers”, more alerted than existed.",
        ],
    },
    {
        "version": "2026.09.25.285",
        "headline": "Commands that went silent, a flag that refused half the chains",
        "fixed": [
            "<b>Four published commands made a locked group go "
            "silent.</b> <code>/walletalpha</code>, "
            "<code>/dailyreport</code>, <code>/deployerstatus</code> "
            "and <code>/flaglist</code> were in Telegram’s menu and "
            "missing from the list the lock gate checks — and "
            "silence is the one signal this bot reserves for “the "
            "message never arrived”. The list is derived from "
            "what is published now, so a new command cannot be left "
            "out of it.",
            "<b><code>/flag</code> rejected every Ethereum, Base, BNB "
            "and Robinhood address</b>, while the watcher went on "
            "checking flags for those buyers on every alert. A wallet "
            "you could not flag was one it kept asking about and never "
            "found.",
            "<b><code>/wallet</code> answered “not tracked” about "
            "wallets you had just added</b> — it read the old "
            "system registry and <code>/add</code> writes your own "
            "list. It also printed “None%” and “None "
            "completed” for figures nobody had measured; those "
            "say so now.",
            "<b>All six buttons under <code>/walletalpha</code> were "
            "dead</b> — their prefix matched no handler, since the "
            "card shipped. Replaced with the three commands that "
            "really exist.",
            "<b>A watch on BNB or Robinhood could never alert.</b> No "
            "poller reads those chains for buys, so the watch sat "
            "there and the silence read as “nobody bought”. The "
            "card says it outright now; price and the watchlist still "
            "work.",
        ],
    },
    {
        "version": "2026.09.25.284",
        "headline": "The radar reads the real universe, and six pages stop reading keys nobody sends",
        "fixed": [
            "<b>The radar’s $100k floor ran AFTER the row limit, so "
            "it filtered the page instead of the universe.</b> The "
            "sweep took the newest 200 launches and then dropped the "
            "ones under the floor — often leaving a handful, out of "
            "a table holding 820,000 rows — then reported a quiet "
            "market. Reported as “it should have a lot more ca’s "
            "being on radar, but it shows very less.” Both the "
            "floor and the chain switch are in the query now, so the "
            "limit picks from what could actually qualify.",
            "<b>The scanner swept 48 hours while the page said 30 "
            "days.</b> The window was widened and the route kept its "
            "own hardcoded copy. The page now prints the window that "
            "was really swept.",
            "<b>Opening any autonomous investigation crashed the "
            "page.</b> It read nested fields off a document the route "
            "sends flat — the detail page for that whole subsystem, "
            "unopenable.",
            "<b>The signals table’s “open” link was a dash on "
            "every row</b>, and its State, Looks and Cost columns were "
            "blank, because the query never selected them.",
            "<b>A healthy autonomous engine showed as a red FAILED "
            "card</b> — the route sent no state, and the card’s "
            "fall-through is failure.",
            "<b>A trimmed timeline read as a complete one</b>, the "
            "Providers page read a queue key the service never "
            "returned, and the wallet page’s <b>Track</b> button "
            "scrolled to an element that does not exist.",
        ],
    },
    {
        "version": "2026.09.25.283",
        "headline": "The Command Centre got 60x faster, and five rankings stopped pretending",
        "fixed": [
            "<b>The Command Centre took 54ms per refresh and 53ms of it "
            "was not the database.</b> It was a free-space reading — a "
            "disk syscall plus a listing of every file on the volume — "
            "taken fresh on every single load, on the page that polls "
            "continuously. It is cached for thirty seconds now and "
            "carries its own age, so a stale reading is never shown as "
            "a live one. The page answers in <b>0.9ms</b>.",
            "<b>The five wallet axes asked the database ten questions "
            "where two would do.</b>",
        ],
    },
    {
        "version": "2026.09.25.282",
        "headline": "Five rankings that could never fill now answer from what we record",
        "fixed": [
            "<b>Top smart money, whales, bots, KOL-like and traders "
            "were permanently empty.</b> Each read a score nothing has "
            "ever written — the table behind them is only ever "
            "filled with <code>trust</code>, and the function that "
            "would write the rest has no callers. Five panels said "
            "“no wallet has enough graded history” about "
            "history that was never read.",
            "<b>They answer from the labels every sighting records "
            "instead</b>, and say so. That is a weaker claim — "
            "“seen under this label most often”, not "
            "“scored highest” — so the column is "
            "headed <b>Seen</b> rather than Score and a count is never "
            "printed as a rating. A real score still wins when one "
            "exists.",
            "<b>An axis with nothing recorded now says that</b>, "
            "rather than implying it looked and judged.",
        ],
    },
    {
        "version": "2026.09.25.281",
        "headline": "One watch list, read by every page that shows watches",
        "fixed": [
            "<b>The Watches page could not see a watch the radar "
            "started.</b> This product keeps two watch records — the "
            "live registry behind <code>/watchlist</code>, and the "
            "wallet-first engine's own table — and the watchboard "
            "read only the first. Seen directly: three open watches in "
            "the engine, zero rows on the page whose whole job is to "
            "list them. The same half-answer was behind the Tokens "
            "page's WATCHING filter and badge, and behind search "
            "replying “never seen” about a token being watched "
            "right now.",
            "<b>There is now one merge and every surface reads it.</b> "
            "It had been written inside the radar, so anything else "
            "wanting the real answer would have had to ask the radar "
            "for it. Each row still says which record holds it — "
            "registry, engine, or both — so two counts that "
            "disagree can be reconciled rather than argued about.",
        ],
    },
    {
        "version": "2026.09.25.280",
        "headline": "Socials are real ticks, and every wallet view says what it holds",
        "added": [
            "<b>X, Telegram and Website are filters now.</b> The tab was "
            "empty with an apology on it, and the apology was half "
            "right: the launch feed carries no socials, but the price "
            "index does and the bot has been reading them for years "
            "with nowhere to put them. A token nobody has read is "
            "<b>unknown</b>, not “has none”, and the tab prints how "
            "many of the tokens in view it can actually speak for.",
        ],
        "changed": [
            "<b>Audit moved onto Metrics.</b> Four tabs became three. "
            "Nobody setting up a radar thinks of “market cap” and “has "
            "the dev dumped” as two different screens.",
        ],
        "fixed": [
            "<b>“Smart money” matched nobody, on every token, ever.</b> "
            "It filters on a wallet's labels; the labels were written "
            "to the record and never read back out of it, so the view "
            "answered “no wallet here matches” about data it had not "
            "been sent.",
            "<b>A view that cannot rank now says so instead of "
            "pretending.</b> “Top discovery” and “Biggest buyers” only "
            "sort, and sorting by a column that is empty for every "
            "wallet is not a ranking — it was handing back the "
            "ordinary list under a name promising an order. Each "
            "button carries how many wallets it would show, and one "
            "with nothing behind it is switched off with the reason on "
            "it rather than leading somewhere blank.",
        ],
    },
    {
        "version": "2026.09.25.279",
        "headline": "The floor is visible, and the bands are buttons",
        "fixed": [
            "<b>The market cap floor is now on the control that it "
            "governs.</b> It was enforced on the server and nowhere on "
            "the screen, so a minimum of $5,000 could be typed, saved "
            "and believed — while the sweep went on reading nothing "
            "under $100,000. The field now carries the floor as its "
            "placeholder, refuses a smaller number, and says why "
            "underneath.",
            "<b>The page said “48 hours” long after the window became a "
            "month.</b> It now prints the real window and the real "
            "floor, both read from the server rather than typed into "
            "the sentence.",
        ],
        "added": [
            "<b>The market cap bands filter the list.</b> They were a "
            "read-out of where the tokens fell; clicking one now shows "
            "that band and nothing else, with its own clear. Tokens the "
            "feed could not price are their own band rather than "
            "quietly absent.",
        ],
    },
    {
        "version": "2026.09.25.278",
        "headline": "A $100k floor, a month of history, and a size breakdown",
        "changed": [
            "<b>Nothing under $100k market cap is looked at.</b> A floor "
            "rather than a condition you can clear — those tokens "
            "are not read at all, so they are never “considered "
            "and rejected” and never bury the real reasons. A pool "
            "the feed could not price is still read: unknown is not "
            "zero.",
            "<b>The universe is a month, not 48 hours.</b> It was two "
            "days because the radar was a new-launch screen; a token "
            "worth $100k is rarely two days old, which is most of why "
            "so few were showing.",
            "<b>A size breakdown above the list</b> — 100k–250k, "
            "250k–500k, 500k–1M, 1M–5M, 5M+ and "
            "unpriced — counted over everything judged, not over "
            "what survived. An empty band stays on screen, because "
            "“0 between 1M and 5M” is the answer to why a "
            "filter is finding nothing.",
        ],
        "fixed": [
            "<b>The holders list is notable wallets now</b> — whale, "
            "rich, dormant, fresh — with a control to pick one "
            "kind, instead of fifty rows that are mostly fish. The "
            "counts above it are still the whole scan.",
            "<b>The Overview’s holder count reads the scan</b> when "
            "the token row has none, so it no longer shows a dash while "
            "the Holders tab shows 459.",
        ],
    },
    {
        "version": "2026.09.25.277",
        "headline": "A token page shows what happened, not what did not",
        "added": [
            "<b>What the radar saw, and when.</b> The market cap and "
            "pool depth at the moment a token first met your conditions "
            "have been recorded since the funnel was built and never "
            "shown — so a token that arrived FROM the radar opened "
            "on a page saying “launch not detected by "
            "RayTrack”.",
            "<b>Scan holders from the token page.</b> The empty holders "
            "panel linked to Discovery so you could paste the address "
            "you were already looking at. It scans in place now, through "
            "the same pipeline.",
        ],
        "changed": [
            "<b>Moments that never happened no longer each get a "
            "tile.</b> “No alert yet” three times, "
            "“never watched”, “not detected” "
            "twice — a wall of absences burying the three readings "
            "that exist. They are one line now. A moment that DID happen "
            "keeps its tile even when no number came out of it, because "
            "“we were there and read nothing” is a finding.",
        ],
    },
    {
        "version": "2026.09.25.276",
        "headline": "A token whose pool has emptied says so",
        "added": [
            "<b>A token page now says when its liquidity is gone.</b> "
            "Both numbers were already on the screen — the pool at "
            "detection and the pool now — in two tiles with the "
            "subtraction left to you. One showed $208.4K and $55.52 and "
            "the page called it “not checked” three times. It "
            "states the drop now, with both readings and when each was "
            "taken.",
            "<b>A Refresh button on the DEX Radar</b>, for when a sweep "
            "lands between the page’s own 90-second polls. It "
            "re-reads the store and costs no provider call.",
        ],
        "notes": [
            "It does not use the word “rug”. A pool empties "
            "because somebody pulled it, because a migration moved it, "
            "or because the token died — and which of those it was "
            "is not something RayTrack read. The measurement is what "
            "there is. A pool that merely shrank, or one too small to "
            "matter, is not flagged at all.",
        ],
    },
    {
        "version": "2026.09.25.275",
        "headline": "Watching counts every watch, and lists them",
        "fixed": [
            "<b>“Watching 0” beside a status bar saying 5.</b> "
            "There are two watch records — the one /watchlist and "
            "the status bar read, and the one the wallet engine opens "
            "— and the chip was counting only the second. A watch "
            "started before the two were wired together, or opened by "
            "the engine alone, lives in just one of them, so counting "
            "either by itself is wrong. It counts both now, and a token "
            "held by both is one watch rather than two.",
        ],
        "added": [
            "<b>The watchlist is on the DEX Radar.</b> Every token being "
            "watched right now, with why it was opened and which record "
            "holds it — watchlist, radar, or both — above the "
            "launches being judged. A watch outlives the 48-hour window, "
            "so these are not a subset of the list below them.",
        ],
    },
    {
        "version": "2026.09.25.274",
        "headline": "A floor of zero was refusing everything",
        "fixed": [
            "<b>Setting Buys, Sells or Wallets to 0 qualified nothing.</b> "
            "“At least 0 buys” asks nothing — but a token "
            "with no trade count on record was then refused by a bound it "
            "could not possibly fail, so a filter with three zeros in it "
            "matched none of two hundred launches. A zero floor is "
            "ignored now. A price-change floor of 0 still means "
            "“up or flat”, because there zero is a real "
            "threshold.",
            "<b>A condition that can never match now says so, loudly.</b> "
            "The launch feed carries market cap, liquidity, volume and "
            "age for every pool; holders and trade counts exist only for "
            "tokens already scanned or bought by a wallet you track. A "
            "holders floor against new launches could only ever reject, "
            "and the page left you to work that out from a grey line.",
        ],
        "changed": [
            "<b>Rejected tokens are hidden until you ask for them.</b> "
            "The list is what qualified; tick “show what "
            "failed” to see the rest with the reason each was "
            "refused. A wall of crosses was reading as a filter being "
            "ignored.",
        ],
    },
    {
        "version": "2026.09.25.273",
        "headline": "The radar was finding nothing. Now it sweeps your filter",
        "fixed": [
            "<b>The sweep and the screen had stopped reading the same "
            "filter.</b> The page listed qualifying tokens while the "
            "radar swept the old saved-preset list — which is now "
            "empty — so no candidate was ever recorded and nothing "
            "could become a watch. It looked like it was working the "
            "whole time. The sweep runs your filter now.",
            "<b>Opening Filters before the page had loaded showed an "
            "empty form</b>, and pressing Apply then cleared every "
            "condition you had set. The form mirrors the live filter "
            "until you type, and Apply waits for the controls.",
        ],
        "changed": [
            "<b>Token age is a row of choices</b> — Any, &lt; 1h, "
            "&lt; 6h, &lt; 24h, &lt; 3d, 1–7d, &gt; 7d — "
            "instead of two boxes asking for a number. Nobody wants a "
            "token “between 7 and 31 hours old”.",
            "<b>Saving a preset now selects it</b>, so you can see it "
            "took.",
            "<b>The page says what it is looking at:</b> new pools from "
            "the last 48 hours that the launch feed caught — not "
            "every token on the exchange. A coin that launched last week "
            "is not in the universe however well it matches.",
        ],
    },
    {
        "version": "2026.09.25.272",
        "headline": "The filter boxes say what they are in",
        "fixed": [
            "<b>Market cap, Liquidity and Volume did not say they are in "
            "dollars.</b> Token age said “(h)” and the money "
            "fields said nothing, so 5000 could have meant anything. They "
            "read <b>($)</b> now, and Dev holds reads <b>(%)</b> in the "
            "same shape. Plain counts stay bare — “Buys "
            "(n)” is noise.",
        ],
    },
    {
        "version": "2026.09.25.271",
        "headline": "Re-scan everything, one at a time",
        "added": [
            "<b>Queue contracts for a re-scan from Discovery.</b> Tick "
            "the ones you want, or press “Queue all” — "
            "every contract in the scan ledger goes into a queue and is "
            "scanned one at a time.",
            "<b>It tells you where it is:</b> how many are waiting, "
            "roughly how long is left, which one is scanning now, and "
            "the reason beside anything that failed. “Stop "
            "queue” drops what is waiting and leaves the one in "
            "flight alone.",
        ],
        "notes": [
            "A queue rather than all at once on purpose. Reading a "
            "token’s holders is the one part of a scan that calls a "
            "provider, and forty of those together earns a rate limit "
            "— on indexes the alert path shares, so the burst would "
            "cost alerts elsewhere. One every 20 seconds gets through "
            "forty in about fifteen minutes and nothing else notices.",
        ],
    },
    {
        "version": "2026.09.25.270",
        "headline": "Tracking works on 0x tokens",
        "fixed": [
            "<b>Tracking an Ethereum, Base, BNB or Robinhood token did "
            "nothing visible.</b> Pressing “Track this token” "
            "started a real subscription and the panel that redrew a "
            "moment later still said <i>Tracking: off</i> — because "
            "the address is stored lower-cased and was being read back "
            "with its capitals, so it was written and then never found "
            "again.",
            "<b>And the part that mattered more:</b> the same miss was "
            "in the check that decides who gets told, so a subscription "
            "on an 0x token could be running, spending its checks, and "
            "delivering to nobody. Solana was never affected — "
            "those addresses are case-sensitive and are left alone.",
        ],
    },
    {
        "version": "2026.09.25.269",
        "headline": "The Radar is a scanner, and Filters is a panel on it",
        "changed": [
            "<b>DEX Radar is the scanner.</b> Pick a chain, and the page "
            "is the tokens being judged — market cap, liquidity, "
            "age, and a tick or a cross with the one condition that "
            "stopped it. Nothing is hidden: what failed is listed with "
            "its reason.",
            "<b>Filters is a panel over that list</b>, opened from the "
            "button beside the chain, so the conditions are set next to "
            "the tokens they are judging instead of on a page of their "
            "own.",
            "<b>There is ONE set of conditions.</b> Protocols, Audit, "
            "Metrics and Socials are four views of it — switching "
            "tabs shows a different section and changes nothing else. A "
            "preset is a saved snapshot of all four together, picked "
            "from one dropdown; edit anything after loading one and it "
            "says Custom.",
            "<b>The eleven example presets are gone.</b> They were the "
            "same few controls at arbitrary different numbers, and two "
            "of them were the Dev sold dropdown wearing a chip. Any you "
            "had edited are kept; the untouched ones are cleared.",
        ],
        "notes": [
            "Radar Controls is now Radar Setup: which chains are swept, "
            "and tokens put on by hand. The conditions live on the "
            "scanner.",
        ],
    },
    {
        "version": "2026.09.25.268",
        "headline": "One filter, and presets are saved copies of it",
        "changed": [
            "<b>Radar Controls is one panel now:</b> the tabs, the "
            "conditions, Apply. Nothing is configured per preset, "
            "because nothing has to be.",
            "<b>A preset is a saved copy of the conditions.</b> Click "
            "one and it loads into the controls; change what you want "
            "and Apply; “Save preset” writes what is on "
            "screen back out under a name.",
            "<b>The sweep reads that one filter.</b> It used to run the "
            "OR of every preset switched on, which is what turned "
            "eleven presets into eleven things to open and set up.",
        ],
        "notes": [
            "The previous release answered “too many things to "
            "configure” by adding a second place to configure. "
            "That panel is gone; anything saved in it is now simply the "
            "filter.",
        ],
    },
    {
        "version": "2026.09.25.267",
        "headline": "Set it once, switch the rest",
        "changed": [
            "<b>A preset is a switch now.</b> “Dev is out” is a "
            "yes or no — one click turns it on or off in the sweep, "
            "and the pencil beside it is there for the few presets that "
            "are more than that. No opening a card to change a number it "
            "does not have.",
            "<b>APPLIES TO EVERYTHING.</b> A liquidity floor, or hiding "
            "what we flagged risky, is a question about the whole radar "
            "— set it once at the top and every preset is judged on "
            "top of it, including ones you add later. Writing it into "
            "each preset never actually worked: they are alternatives, so "
            "the next one you make would not have had it.",
            "<b>A token stopped by that gate says so</b> — "
            "“thin liquidity (applies to everything)” — "
            "rather than blaming whichever preset was asked first.",
        ],
    },
    {
        "version": "2026.09.25.266",
        "headline": "Radar controls, compact",
        "changed": [
            "<b>The radar controls are a curated dozen now, in four "
            "tabs</b> — Protocols, Audit, Metrics, Socials — "
            "instead of every filter the scanner can answer laid out as "
            "its own pair of boxes, inside a card, once per preset. The "
            "engine still answers all of them and a saved preset still "
            "carries all of them; the screen no longer asks you to set "
            "them by hand.",
            "<b>A preset is a saved set of conditions.</b> Pick one from "
            "the row of chips and it loads into the controls; change "
            "what you want and press Apply. No more editing eleven "
            "stacked cards to find the one you meant.",
            "<b>Two new conditions the store could already answer:</b> "
            "hide tokens our own validator flagged risky, and a floor on "
            "what the dev still holds. Neither costs a lookup.",
        ],
        "notes": [
            "Snipers, bundles, top-10 holder share and socials are "
            "listed on their tabs, greyed, with the reason each one is "
            "not collected — rather than left off with no "
            "explanation or offered as a control that could never fire.",
        ],
    },
    {
        "version": "2026.09.25.265",
        "headline": "Wealth fills in",
        "fixed": [
            "<b>A partly priced portfolio was being thrown away.</b> The "
            "wallet’s worth was stored only when EVERY holding "
            "priced — so a wallet where nine of eleven tokens had a "
            "price, a perfectly good “at least” figure, was "
            "recorded as nothing at all. That is why Rankings said "
            "“not priced” about wallets the bot had already "
            "read the holdings of: not a missing read, a discarded "
            "answer. Floors are kept now, and labelled as floors.",
        ],
        "added": [
            "<b>“Price top wallets” on the Rankings page.</b> "
            "Portfolio worth is the one column that cannot come from what "
            "RayTrack already stores — only a provider knows it. The "
            "button reads the top ten wallets on the list that have no "
            "worth on record, once, and stores what it finds. It skips "
            "wallets already priced and chains with no portfolio source, "
            "so pressing it twice costs nothing the second time.",
        ],
    },
    {
        "version": "2026.09.25.264",
        "headline": "The discovery score says how sure it is",
        "added": [
            "<b>The discovery score now shows its own confidence.</b> It "
            "has always worked out a band, and a list of the parts it "
            "could not measure, and stored both — so a 41.3 resting "
            "on three sightings with nothing graded looked exactly like "
            "a 41.3 resting on thirty with twelve graded. The band sits "
            "beside the number and the hover names what was not "
            "measured. The download carries it too.",
        ],
    },
    {
        "version": "2026.09.25.263",
        "headline": "The rankings fill their own columns",
        "fixed": [
            "<b>Wealth and Last seen were empty on nine of the eleven "
            "rankings, on every row.</b> Both columns are drawn for every "
            "ranking, but only two of the queries ever read the wallet "
            "table — so those headings sat over a fact nothing had "
            "asked for. Every ranking now carries the wallet’s worth, "
            "what it was watched putting in, its positions and when it "
            "was last seen.",
            "<b>The same number was printed twice under two headings.</b> "
            "“Worth” and “Wealth” were one field; so "
            "were Realised and the profit-takers score, Staged positions "
            "and the DCA score, Dormancy and the dormant score, Avg peak "
            "and the early score. The duplicates are gone.",
            "<b>A floor now says it is a floor.</b> A wealth figure the "
            "bot could only establish a minimum for reads "
            "“≥ $337.2K”, and a blank says which kind of "
            "blank it is — BNB and Robinhood have no portfolio source "
            "at all, which is a limit, not a gap.",
            "<b>The window tabs did nothing on two rankings.</b> Discovery "
            "and smart money ignored 30D/90D/6M/1Y and returned the same "
            "rows every time while the page said which window it was "
            "showing. The smart-money list also advertised a sample floor "
            "it never applied.",
            "<b>Downloads carried almost none of it.</b> The main column "
            "was empty in every TXT and CSV ever exported — they read "
            "a field the rankings have never produced — and the "
            "spreadsheet used the Wallets page’s column list, so 39 "
            "of its 44 columns were permanently blank and none of them "
            "was the wallet address. Files now carry the columns on the "
            "screen, and the sample floor you set travels with them.",
        ],
        "added": [
            "<b>Best signal</b> on the discovery and smart-money lists — "
            "it was being fetched on every refresh and thrown away.",
        ],
        "notes": [
            "A wallet’s portfolio worth still needs a price read, so "
            "where none has ever answered the cell says exactly that "
            "rather than showing a zero. “Capital watched” is "
            "beside it and needs no lookup at all.",
        ],
    },
    {
        "version": "2026.09.25.262",
        "headline": "Open a token, see what it is worth",
        "added": [
            "<b>Opening a token now reads its market, once.</b> A token "
            "off the DEX Radar that nothing had ever sampled showed an "
            "empty page — a detection market cap from its launch, and "
            "NOT MEASURED for everything since — and the only way to "
            "get a current number was to start watching it, which spends "
            "a call every sweep for as long as the watch lives. Opening "
            "the page is the request now: one read, stored, and it starts "
            "nothing. No watch, no tracking, no schedule.",
            "<b>A “Read now” button</b> beside Watch, for taking a "
            "fresh reading whenever you want one. The automatic read "
            "happens only when there is nothing to show, once per token, "
            "so a page left open or refreshed never turns into a poller.",
        ],
        "fixed": [
            "<b>A fully diluted value was being shown as a market cap.</b> "
            "Three places fell back to FDV when an index reported no "
            "market cap, and all three then threw away which number they "
            "had stored — so a token with most of its supply locked "
            "showed a figure several times its real cap under "
            "“Current MC”. Which one it is is stored beside it "
            "now, and the tile relabels itself.",
            "<b>Readings taken from DexScreener now say so.</b> The other "
            "two indexes always named themselves and the one that answers "
            "first never did, so most stored readings were attributed to "
            "“market index” and provenance stopped there.",
            "<b>A token an index would not answer about is no longer "
            "reported as unlisted.</b> A rate limit and a token nobody "
            "has listed look identical from here, and only one of them is "
            "a fact about the token.",
        ],
        "notes": [
            "Holder counts still need a holder scan and are not part of "
            "this — the page keeps saying they are not measured rather "
            "than filling the column with something it did not read.",
            "A token no index carries yet says exactly that, instead of "
            "leaving a blank tile that reads as a verdict on the token.",
        ],
    },
    {
        "version": "2026.09.25.261",
        "headline": "Where alpha stops, on the screen",
        "fixed": [
            "<b>“Nothing detected” was being reported about the "
            "half of the engine that works.</b> The pipeline check counted "
            "only the old token-watcher's events. The wallet-first engine "
            "— what this bot actually is — records its own, and "
            "they were not being counted, so a day in which it saw "
            "everything it was meant to still read as an idle watcher. "
            "Both are counted now, and shown separately.",
        ],
        "changed": [
            "<b>A token that did not qualify leads with what is wrong with "
            "it</b>, not with what the radar could not read. Only three "
            "reasons fit on a row, and “no volume reading” was "
            "crowding out “far too large”.",
        ],
        "added": [
            "<b>Operations now shows where alpha stops</b>, in four "
            "numbers: seen, became an alert, routed, actually sent. The "
            "gap between two of them is the broken stage. This was being "
            "worked out correctly for several releases and served to no "
            "page, so the one question worth asking had an answer nobody "
            "could see.",
        ],
    },
    {
        "version": "2026.09.25.260",
        "headline": "Volume and price-change filters, free",
        "fixed": [
            "<b>A saved preset was scanning without most of its "
            "conditions.</b> Running one from the radar took its bounds "
            "through a list of eleven names while the radar had grown to "
            "twenty-five, so fourteen were silently dropped — every "
            "activity condition, the dev-holding ceiling, both new ones. "
            "“Wallets we track bought it” was therefore "
            "scanning with no condition at all and qualifying the whole "
            "feed, which looks exactly like the radar working. One list "
            "now, so a condition on the screen is a condition in the scan.",
            "<b>Volume and 24h price change are conditions now</b>, and "
            "they cost nothing. Both numbers were already arriving in the "
            "same response that gives the radar its market cap and "
            "liquidity, and were being thrown away — so the volume "
            "filter could only ever answer “quiet” and price "
            "change was written off as needing a paid lookup per token. "
            "It needs none.",
            "<b>Two presets that use them:</b> “Trading hard” "
            "(turnover against a small cap) and “Sold off, still "
            "liquid” — down 25%+ in a day with the liquidity "
            "still there, which is where a buyer with conviction shows up "
            "and a chart-chaser does not.",
        ],
        "notes": [
            "Tokens already on record keep an empty volume until the feed "
            "sees them again; a volume filter reports those as unknown "
            "rather than quietly failing them as zero.",
        ],
    },
    {
        "version": "2026.09.25.259",
        "headline": "Qualifying tokens actually qualify",
        "fixed": [
            "<b>The radar's QUALIFYING TOKENS list was showing everything.</b> "
            "With no filter picked it judged each launch against no "
            "conditions at all — which nothing can fail — so a "
            "$3.4K pool with $2.7K of liquidity arrived stamped “meets "
            "every condition” beside a real candidate. Nine presets "
            "were switched on and not one of them was being asked. The list "
            "now judges every launch against every preset you have switched "
            "on, and a token qualifies if it matches any one of them.",
            "<b>Each row says which preset took it</b> — by name, "
            "instead of “meets every condition” — and a "
            "token that did not qualify says what was wrong with it rather "
            "than repeating the same complaint once per preset.",
            "<b>The raw, unjudged feed is still there</b> at the foot of the "
            "conditions menu, for when the question really is what the "
            "universe looks like. It is just no longer the default on a "
            "panel headed QUALIFYING TOKENS.",
        ],
    },
    {
        "version": "2026.09.25.258",
        "headline": "The dashboard loads after a deploy",
        "fixed": [
            "<b>The Positive outcome filter was showing losers.</b> It "
            "filtered on the PEAK — the best a token ever reached — "
            "while the table showed the outcome at the horizon you picked. "
            "An alert down 71% at 24h still had a positive peak, so it came "
            "back under “Positive”. The filter now means the column "
            "on screen: pick 24h and Positive, get what was actually up at "
            "24h.",
            "<b>A stale browser tab could not load the dashboard at all.</b> "
            "Every deploy renames the bundle and deletes the old one, so a "
            "browser holding a cached page asked for a file that was gone "
            "— and the server answered with the page itself, and a 200. "
            "The browser will not run a web page as code, so you got a "
            "blank screen with nothing in the console to explain it. A "
            "missing file is a 404 now, and the page itself is never "
            "cached, so a deploy reaches you without a hard refresh.",
        ],
    },
    {
        "version": "2026.09.25.257",
        "headline": "Exports on the tabs that had none, and deploys stop "
                    "answering 502",
        "fixed": [
            "<b>A deploy no longer errors while it boots.</b> The storage "
            "reclaim was launched as a background task, which looked "
            "non-blocking and was not — database writes are "
            "synchronous, so a 50,000-row delete ran on the event loop and "
            "took every page with it. The whole reclaim window answered "
            "502. It runs on its own thread now.",
        ],
        "added": [
            "<b>Top Wallets, Candidates and Watchers can be exported</b> "
            "— XLSX, CSV or JSON. None of the three had any export at "
            "all. The file is what MATCHED your filters, not the rows that "
            "happened to be on screen.",
        ],
    },
    {
        "version": "2026.09.25.256",
        "headline": "“Track this token” actually tracks the token",
        "fixed": [
            "<b>The track button opened a form instead of tracking.</b> "
            "Reported as “it keeps looping — it doesn’t actually "
            "start the tracking”, and that is exactly what it did: the "
            "button opened the alert settings, whose Save sat at the "
            "bottom of about thirty buttons, so you configured, still saw "
            "TRACKING: OFF, and pressed Track again. It starts tracking "
            "now — 24h, wallet events, checked hourly — and the "
            "settings are for changing it afterwards.",
            "<b>Save is on the first row of the settings too</b>, not "
            "only the last, so the commit is always on screen.",
        ],
        "added": [
            "<b>The Radar is a scanner.</b> Pick a chain and conditions "
            "and see the token universe being judged — what qualified, "
            "what did not, and the one bound that stopped each one. The "
            "three big summary cards are gone; the counts are a line.",
            "<b>Activity filters</b>, all answered from trades this bot "
            "already recorded, so they cost nothing: transactions, buys, "
            "sells, buys-per-sell, unique buyers, and how many wallets "
            "<i>you track</i> bought it. Plus how much the dev still "
            "holds, as a percent of supply.",
        ],
        "known": [
            "<b>Volume, price change, social links and sniper/bundle "
            "shares are still missing</b> from the filters. Each needs a "
            "provider call per token, which would turn opening the radar "
            "into a bill — they belong in a second pass over the few "
            "tokens that already qualified, and that is not built yet.",
        ],
    },
    {
        "version": "2026.09.25.255",
        "headline": "XLSX exports, a bigger scan history, and the AI pages "
                    "out of the way",
        "added": [
            "<b>Every wallet export can be XLSX</b> — wallets, dormant, "
            "rankings, a single wallet, a token’s holders. Numbers "
            "arrive as numbers so a column actually sums, and a value that "
            "was never measured arrives as an EMPTY cell rather than a "
            "zero — a zero joins an average, a blank cannot. CSV, JSON "
            "and text are unchanged.",
            "<b>Alerts have a home even when nothing is configured.</b> "
            "With no chat set they go to the testing group rather than "
            "nowhere: a producer firing into an empty list looks exactly "
            "like one that never fired.",
        ],
        "changed": [
            "<b>Previously scanned shows 20 a page</b>, not 10. Nothing is "
            "truncated — every scan is kept and the pager walks all "
            "of them.",
            "<b>Engine and Learning are hidden.</b> Already switched off, "
            "and now out of the sidebar and every tab strip so no page of "
            "theirs polls anything. Still reachable by URL and search — "
            "nothing was deleted.",
        ],
        "fixed": [
            "<b>The alpha diagnostic was reading the wrong stage.</b> It "
            "assumed the four stages were a chain and reported “nothing "
            "detected” while 19 signals had been routed and none sent. "
            "It names the most actionable gap now, not the earliest one.",
        ],
    },
    {
        "version": "2026.09.25.254",
        "headline": "The radar promotes what it finds, and /dexradar",
        "added": [
            "<b>The radar now promotes candidates to real watches.</b> "
            "It had no second stage at all — every token it found "
            "aged out three days later, so it discovered things and "
            "then forgot all of them. A candidate is promoted when a "
            "tracked wallet buys it, when several do, when its "
            "liquidity grows, or because you chose it — and the "
            "watch records which.",
            "<b>/dexradar</b> — what the radar is scanning for and "
            "what it has promoted, in the home room. In /help.",
            "<b>/watchlist shows what the radar found</b>, in its own "
            "section. The two were separate lists that had never "
            "heard of each other.",
        ],
    },
    {
        "version": "2026.09.25.253",
        "headline": "Alerts reach the home group, and the shadow engines "
                    "stop eating the disk",
        "fixed": [
            "<b>Nothing was ever delivered.</b> 33 alert producers were "
            "wired and live; none had fired once. Two gates, both shut: "
            "<code>OPS_ENABLED</code> stopped every producer before it "
            "dispatched, and past that no room had a routing rule, so "
            "everything came back “not configured”. Neither was "
            "visible from anywhere.",
            "<b>The home group is routed by default now</b> — wallet, "
            "cluster, deployment, funding, market and intelligence alerts, "
            "with no dashboard opt-in, surviving restarts. Operational "
            "noise goes to the admin DM instead. A room that redeemed an "
            "access code still gets nothing until you route it, and a "
            "family you switch off stays off.",
        ],
        "added": [
            "<b>/health now says where alpha stops.</b> Four stages — "
            "detected, persisted, dispatched, delivered — each with its "
            "own timestamp and 24h count, and a sentence naming the first "
            "stage that explains a gap.",
        ],
        "changed": [
            "<b>The autonomous engine, pattern mining and learning now "
            "default to OFF.</b> All three defaulted to ON and nobody had "
            "set them. In one afternoon they wrote 267,232 learning "
            "outcomes, 201,405 checkpoints and 76,874 features — into "
            "the volume that hit 100% last week and took every write down "
            "with it. None of them can send you anything.",
            "<b>And their derived data is being cleared</b>, in bounded "
            "batches, on the reclaim pass. Snapshots, measurements and "
            "recomputable features go; wallet profiles, clusters, "
            "relationships, patterns, trades and alerts are untouched.",
        ],
        "known": [
            "<b>No alert has fired recently</b> despite ~16,000 new trades. "
            "Routing was only half the problem; the other half is upstream "
            "and the new /health block is what will name it.",
        ],
    },
    {
        "version": "2026.09.25.252",
        "headline": "Nine radar presets, real ranges, and a dev filter",
        "added": [
            "<b>Six more presets</b>: Dev still in, Dev is out, Survivors, "
            "Deep for its size, Has a crowd, Very early — beside New "
            "coins, Microcap and Momentum.",
            "<b>Every bound is a range now.</b> Market cap, liquidity, age "
            "and holders each read <i>from → to</i> instead of two "
            "columns you had to pair up yourself.",
            "<b>Filter on whether the dev sold.</b> Any, still holding, or "
            "has sold — read from the deployer’s own trades, so it "
            "costs nothing. A deployer this bot has no trades for is "
            "UNKNOWN and is refused rather than counted as clean.",
            "<b>Holder floors work now.</b> They were badged “cannot "
            "fire” because the launch feed carries no holder count — "
            "true of the feed, false of the bot, which stores one every "
            "time it audits a token. A holder ceiling was added too.",
            "<b>Filter by launchpad</b>, from the ones actually recorded.",
        ],
        "changed": [
            "<b>The preset editor is a card per preset</b> rather than a "
            "twelve-column table you had to count headers across. It "
            "collapses to one column on a phone.",
        ],
        "known": [
            "<b>Fees paid and CTO are not offered</b>, because this bot "
            "holds neither from any source, and a filter on a number "
            "nothing can supply matches nothing for ever while looking "
            "like it works. What each bound reads, and what the missing "
            "ones would cost, is written down in "
            "<code>docs/RADAR_FIELDS.md</code>.",
            "<b>Holders and dev-sold are known for a subset.</b> Both read "
            "this bot’s own records, so they answer for tokens and "
            "wallets it has already seen and refuse the rest rather than "
            "guessing.",
        ],
    },
    {
        "version": "2026.09.25.251",
        "headline": "Radar Controls: chains, presets, and tokens you choose",
        "added": [
            "<b>A Radar Controls page</b> (Radar → Controls). Edit any "
            "preset in place — name, chain, age, market cap, liquidity, "
            "holders — switch one off, delete one, or create a new one.",
            "<b>Chains switch on and off.</b> A chain switched off is not "
            "swept at all, whatever the presets say, so nothing on it is "
            "counted as considered rather than counted and rejected.",
            "<b>Put a contract on the radar by hand.</b> It lands as a "
            "candidate, not as a watch — escalation is still the only "
            "way onto the watchlist and it still records a reason.",
            "<b>Link the watchlist to the radar</b>, under its own "
            "category. A mirror, not a move: the watch stays the authority "
            "on its own token.",
            "<b>The funnel now says HOW each token got there</b> — found "
            "by a preset, added by hand, or from the watchlist — with a "
            "tab for each. A token you typed in is not a discovery, and "
            "counting it as one would flatter the radar.",
        ],
        "changed": [
            "<b>The sidebar’s AUTONOMOUS section is now RADAR.</b> Engine "
            "and Learning moved under Intelligence, which is what they "
            "are; nothing was deleted and both still work. They were "
            "holding two of the sidebar’s scarcest rows for a subsystem "
            "that cannot send you anything.",
        ],
    },
    {
        "version": "2026.09.25.250",
        "headline": "Tracking cards: every wallet links out, and a holding "
                    "is no longer called a purchase",
        "fixed": [
            "<b>“Position crosses” was reporting a holding as a buy.</b> "
            "A card reading “12 new buys · net +$606k” was twelve wallets "
            "whose <i>bags</i> crossed a threshold — not twelve purchases, "
            "and not $606k of anything spent. A wallet that put in $3k and "
            "rode it to $146k was printed as having bought $146k. It now "
            "reads “now holds $146k (over $10.0k)”, and a crossing is "
            "counted separately from money that actually moved.",
            "<b>A card of nothing but crossings no longer claims a net.</b> "
            "“net +$0” reads as a day of balanced trading rather than as no "
            "trade seen at all.",
        ],
        "added": [
            "<b>Every wallet on a tracking card links to the explorer.</b> "
            "The full address is still there to tap and copy; the link sits "
            "beside it, labelled with where it goes — etherscan.io, "
            "basescan.org, bscscan.com, gmgn.ai on Solana.",
            "<b>And a link to the transaction, where there is one.</b> A "
            "single buy links its tx. A row that merged six trades does not "
            "offer one, and a position crossing has no transaction behind "
            "it at all.",
        ],
        "changed": [
            "<b>Ethereum and Base links now open Etherscan and Basescan</b> "
            "rather than Blockscout, which this bot reads for data because "
            "it needs no key — but which goes down often enough that it is "
            "the wrong place to send somebody.",
        ],
    },
    {
        "version": "2026.09.25.249",
        "headline": "The investigation agent is gone",
        "removed": [
            "<b>The investigation agent, deleted entire</b> — the package, "
            "its dashboard pages, its API, its two alert categories and "
            "its four database tables. It ran in SHADOW and only SHADOW: "
            "it could not send you anything, could not suppress anything, "
            "and nothing was allowed to read what it concluded. It had "
            "completed 42 investigations and been idle for five days.",
            "<b>Its tables are dropped, not just abandoned.</b> Taking a "
            "table out of the schema stops it being created and does "
            "nothing at all to the one already on the disk — and an "
            "abandoned table with no code left to bound it is exactly what "
            "filled the volume last week.",
        ],
        "changed": [
            "<b>Investigations still have a sidebar row</b>, now showing "
            "the engine's own. Same question, and those are still written.",
        ],
        "notes": [
            "<b>Remove <code>AGENT_ENABLED</code> from Railway.</b> Nothing "
            "reads it any more. The DEX radar is what replaces it.",
        ],
    },
    {
        "version": "2026.09.25.248",
        "headline": "DEX Radar and Live Tokens are in the sidebar now",
        "changed": [
            "<b>DEX Radar and Live Tokens have their own rows</b> under "
            "Monitor. They shipped as tabs behind Tokens, which meant you "
            "had to already know they existed to find them — reported as "
            "“I cant see the radar”, and that was fair.",
            "<b>Tokens moved one click, to pay for one of the rows.</b> "
            "It is the first tab of the same group, beside Live Tokens, "
            "Radar, Watchboard and Watches. Nothing was removed and every "
            "link still works; the sidebar just leads with the two screens "
            "the product is actually about.",
        ],
        "fixed": [
            "<b>The sidebar always highlights exactly one row.</b> Two "
            "rows lit at once, or none, and neither can tell you where you "
            "are. Standing on a Launchpads link had been lighting nothing "
            "at all.",
        ],
        "notes": [
            "<b>The autonomous engine is running</b>, and has been. It "
            "cannot send you anything — no alert, no card, nothing in "
            "Telegram — but it is reading, investigating and writing all "
            "day, and its tables are the two largest in the database. Ask "
            "for the numbers if you want them; turning it off is one "
            "setting.",
        ],
    },
    {
        "version": "2026.09.25.247",
        "headline": "The /scan holder card: wrong numbers, and a wall of text",
        "fixed": [
            "<b>Entry prices could describe the wrong token entirely.</b> "
            "The price index was never told which side of a pool to read, "
            "so it priced whichever token the pool calls its base — and a "
            "token sitting on the other side got its partner's price. That "
            "is where “Entry first $449.51B MC” came from on a wallet "
            "holding $19,800: the candles had returned SOL's price. Every "
            "figure built on it — the average entry, “paid for what it "
            "holds”, the floating loss, “-100% since” — was wrong the same "
            "way, and all of it looked like fact.",
            "<b>And now two sources have to agree.</b> The index is one "
            "opinion; what the wallet actually handed over in its own buy "
            "is another, and it cannot be wrong about what was paid. When "
            "they differ by more than a hundredfold the buy wins and the "
            "card says so.",
            "<b>Every row separates its label from its value.</b> “Trades "
            "Bought 2 times, never sold” was one run-on line; it reads "
            "“Trades — Bought 2 times, never sold” now, and the longest "
            "lines are shorter so they stop wrapping into paragraphs.",
        ],
    },
    {
        "version": "2026.09.25.246",
        "headline": "You can finally see the wallet-first engine",
        "added": [
            "<b>Live Tokens</b> (Tokens → Live Tokens): every token being "
            "watched and <b>why</b> — tracked wallet, manual, or radar. "
            "How many of your wallets are in it, the capital behind them, "
            "the market cap it was first seen at against now, the "
            "multiple, the peak, and how long the watch has left. Tabs for "
            "wallet-triggered, manual, radar, winners and archived.",
            "<b>DEX Radar</b> (Tokens → Radar): your saved filters, what "
            "each one is bounded by, when it last ran and how many tokens "
            "it considered — then the candidates it found, which filter "
            "found each one, and why anything was promoted or dropped.",
            "<b>A filter that cannot match anything says so on its row</b>, "
            "with a banner explaining that it is waiting on a data source "
            "rather than finding nothing.",
        ],
        "known": [
            "A multiple shows a dash, never 1.0x, when the token has no "
            "starting market cap recorded — it has not been measured, "
            "which is not the same as not having moved.",
        ],
    },
    {
        "version": "2026.09.25.245",
        "headline": "Say what the tidy-up actually did",
        "fixed": [
            "<b>The hourly tidy-up now reports itself.</b> It was "
            "impossible to tell from outside whether it was running, "
            "failing, or correctly finding nothing old enough to remove — "
            "and a failure was being swallowed into a silent zero. It "
            "reports what it removed, and when, and a failure as a "
            "failure.",
        ],
    },
    {
        "version": "2026.09.25.244",
        "headline": "One request per screen",
        "added": [
            "<b>A product API that answers a whole screen in one call.</b> "
            "The Command Centre, the wallet list, a single wallet, the "
            "watchlist, a token, candidates, radar and system each have "
            "one endpoint now — instead of a page stitching several "
            "together and showing you four different instants at once.",
        ],
        "known": [
            "It composes; it does not compute. Every figure comes from the "
            "service that already owns it, so Telegram and the dashboard "
            "cannot drift apart. And nothing in it calls a provider — "
            "opening a page should never cost money.",
        ],
    },
    {
        "version": "2026.09.25.243",
        "headline": "DEX Radar, and it costs nothing to run",
        "added": [
            "<b>Radar watches new tokens chain-wide without spending "
            "anything.</b> The deployment watcher already sees them, so "
            "radar reads what RayTrack has rather than asking a provider — "
            "three saved filters run over it each pass, and a token only "
            "becomes a real watch when something justifies it.",
            "<b>A filter that can never match now says so.</b> The example "
            "filters all wanted a holder count the free feed does not "
            "carry, which would have meant three filters quietly matching "
            "nothing for ever while looking like they were working. They "
            "use age, value and liquidity instead, and any filter asking "
            "for a field it never receives is named.",
        ],
        "known": [
            "A radar candidate is a row, not a watch. It is promoted only "
            "when a tracked wallet buys it or the market moves — and if "
            "nothing justifies a look within three days it is dropped, "
            "kept in place rather than deleted so the same token turning "
            "up again is recognisably a repeat.",
        ],
    },
    {
        "version": "2026.09.25.242",
        "headline": "The wallet-first engine can speak, and /watch joins it",
        "added": [
            "<b>Seven alert types are wired</b>: several tracked wallets in "
            "one token (one card with the total, never one per wallet), "
            "2x/5x milestones, 10x/20x winners, early buyers recovered, new "
            "wallet candidates with the evidence behind them, and wallets "
            "promoted or retired.",
            "<b><code>/watch</code> now goes through the same token-watch "
            "system</b> the tracked wallets use — so a token you watch by "
            "hand gets the same milestone tracking, the same wallet "
            "participation and the same history. A token already watched "
            "because a wallet bought it keeps its original reason and its "
            "starting market cap.",
        ],
        "known": [
            "Alerts route through the existing notification system, so they "
            "reach only destinations you have configured — and they need "
            "<code>OPS_ENABLED</code> switched on. Nothing is sent to a room "
            "that did not ask for it.",
            "The tracked-wallet-buy alert stays deliberately silent. It "
            "would describe the same trade your whale and dormant alerts "
            "already cover, and two cards for one buy is how a channel gets "
            "muted. It is switched on only after a parity test.",
        ],
    },
    {
        "version": "2026.09.25.241",
        "headline": "The wallet-first pass is supervised like everything else",
        "added": [
            "<b>The wallet-first worker is registered with the existing "
            "supervisor.</b> If it dies it gets restarted, and its health "
            "reports how many wallets are tracked, how many watches are "
            "open and when it last completed a pass.",
            "<b>“On but with nothing to track” is a different state from "
            "“off”</b>, and it now says which — the loop cannot do "
            "anything without a wallet universe, and silence about that "
            "would look identical to a broken worker.",
        ],
    },
    {
        "version": "2026.09.25.240",
        "headline": "/walletalpha",
        "added": [
            "<b>One command for the whole wallet-first picture.</b> "
            "<code>/walletalpha</code> shows how many wallets you track "
            "and in what state, the live token watches, any token several "
            "tracked wallets are in (with the total capital behind it), "
            "milestones hit in the last day, new wallet candidates waiting "
            "on you, and what was promoted or retired.",
            "<b>It ends with what needs you, or says nothing does.</b> "
            "Every number is a stored row — the card triggers no provider "
            "call, because a summary you glance at should not cost money "
            "each time you look.",
        ],
    },
    {
        "version": "2026.09.25.239",
        "headline": "Take the intelligence out before the disk is cleared",
        "added": [
            "<b>An intelligence export you can keep.</b> "
            "<code>/admin/api/export/intelligence.md</code> reads the "
            "store and hands back a markdown file: what it held, every "
            "wallet profile, the learned patterns, the clusters, the alert "
            "history, and a per-wallet summary of all 129,578 trades.",
            "<b>It says what it leaves behind.</b> Raw trade legs, the "
            "millions of model-training rows and the investigation "
            "snapshots are named as omitted rather than quietly dropped — "
            "a backup that hides what it skipped is worse than one that "
            "tells you.",
        ],
        "known": [
            "Read-only, and authorised like every other admin route. It "
            "reads no key or secret. Reads still work on a full disk, "
            "which is the only reason this is possible at all — the store "
            "cannot currently write a single byte.",
        ],
    },
    {
        "version": "2026.09.25.238",
        "headline": "RayTrack 2.0: the wallet-first engine",
        "added": [
            "<b>Tracked wallets are now the primary thing RayTrack "
            "watches.</b> When one of them buys a contract, that token is "
            "watched automatically — no <code>/watch</code> needed, "
            "nothing to set up. More tracked wallets buying the same token "
            "join that one watch rather than starting new ones, so five "
            "wallets in a token is one prominent card with the total "
            "capital behind it, not five identical messages.",
            "<b>Watches look after themselves.</b> Each is reconsidered on "
            "a schedule and either extended with a stated reason, marked "
            "at 2x/5x/10x/20x, or archived with an outcome. A token with "
            "no tracked wallet and nothing happening is archived without "
            "costing a single market lookup.",
            "<b>Wallets are measured, then judged — never the other way "
            "round.</b> New wallets get seven days of observation, and a "
            "thin sample is held rather than decided: one loss is never "
            "enough to retire, one big win never enough to promote.",
            "<b>Winners are excavated.</b> When a watched token runs, the "
            "earliest buyers in our own records become candidates — but "
            "only wallets that turn up early in several winners, and a "
            "candidate is a proposal with its evidence attached, never an "
            "automatic follow.",
            "<b>Importing wallets tells you exactly what it refused</b> "
            "and why, line by line, because a wallet silently dropped is "
            "one you believe is tracked and is not.",
        ],
        "known": [
            "The new alert categories are configurable but deliberately "
            "send nothing yet. Your existing whale, fresh-wallet and "
            "dormant alerts describe the same trades, and two cards for "
            "one buy is how a channel gets muted — so who sends what is "
            "settled first, in writing, before anything is switched on.",
        ],
    },
    {
        "version": "2026.09.25.237",
        "headline": "RayTrack 2.0: the product objective is now written down",
        "added": [
            "<b>What RayTrack is for now lives in one place</b> — "
            "<code>docs/RAYTRACK_OBJECTIVE.md</code>. RayTrack is a "
            "wallet-first alpha engine: track useful wallets, watch the "
            "tokens they buy, measure what happens, dig out the early "
            "buyers of the winners, and promote the wallets that keep "
            "finding them. A token is watched because a wallet touched it.",
            "<b>It also says what this is NOT</b> — chain-wide scanning, a "
            "second AI brain, a second notification system, KPI walls. "
            "Three documents here have described the product at different "
            "times and a reader who found the wrong one built the wrong "
            "thing; there is one now, and a test fails if a second appears.",
            "<b>/health reports which product this build thinks it is</b> "
            "(<code>config.objective_version</code>). A release string says "
            "what shipped, not what it was trying to be.",
        ],
    },
    {
        "version": "2026.09.25.236",
        "headline": "Say why the store could not free itself",
        "fixed": [
            "<b>The first rescue attempt failed into a log nobody could "
            "read.</b> At zero bytes free even dropping a table can be "
            "refused — it still has to record the pages it freed, and the "
            "log cannot grow. The attempt now reports what it tried and "
            "what refused it, on /health, which is the whole reason this "
            "took a day to find the first time.",
            "<b>And it tries harder.</b> If dropping the table cannot get "
            "the room, emptying it is attempted instead — a different "
            "operation internally, and a cheaper one.",
        ],
    },
    {
        "version": "2026.09.25.235",
        "headline": "The store can write again, and cannot fill up like that again",
        "fixed": [
            "<b>The disk is unblocked.</b> "
            "<code>autonomous_checkpoints</code> held 1.95 million rows, "
            "each carrying two JSON blobs, and was most of a 4.3GB "
            "database on a 4.4GB volume. It is dropped and recreated "
            "empty. The file itself does not shrink — the space goes back "
            "to the database's own free list — but that is what it needed: "
            "writes work again immediately.",
            "<b>It can only ever happen once.</b> The volume still reads "
            "as full afterwards, so a condition like “the disk is full” "
            "would be true on the next restart too and would destroy "
            "whatever had been written since. A marker in the schema "
            "records that it ran.",
        ],
        "added": [
            "<b>Both runaway tables now have a bound</b>, in one place, "
            "run hourly. Checkpoints are kept for 21 days and measured "
            "learning outcomes for 180.",
            "<b>A bound that does not break a reader.</b> Investigations "
            "compare the latest two snapshots and treat one as “not enough "
            "data” rather than “nothing changed”, so deleting purely by "
            "age would take the last snapshot of every investigation that "
            "had been quiet — exactly the ones that need it. The newest "
            "few of each are kept whatever their age, and an outcome still "
            "waiting for its horizon is never touched.",
        ],
    },
    {
        "version": "2026.09.25.234",
        "headline": "/health lists the rest of the volume too",
        "added": [
            "<b>The files beside the database.</b> They came to about "
            "175MB of a 4,469MB volume with nothing free — and on a store "
            "too full to commit a transaction, a file that can be deleted "
            "without asking SQLite for anything is the only way out. They "
            "were not listed anywhere. Names and sizes only.",
        ],
    },
    {
        "version": "2026.09.25.233",
        "headline": "/health now says WHICH table filled the disk",
        "added": [
            "<b>The biggest tables by row count, on /health.</b> Knowing "
            "the volume is full is half an answer; the next question is "
            "always which table, and this build has no <code>dbstat</code> "
            "to ask. Measured in a background thread and only ever read "
            "back from a cache — a count over every table of a "
            "four-gigabyte store is seconds of work, and doing that inside "
            "the health route would be a second outage.",
            "<b>What the boot reclaim managed</b> is reported too: rows "
            "pruned, the log folded back in, and room left afterwards. On "
            "a volume with nothing left even a delete can fail, because it "
            "is a transaction and a transaction needs journal room — so "
            "“the prune could not run” is now something you can read "
            "rather than infer.",
        ],
    },
    {
        "version": "2026.09.25.232",
        "headline": "The store had run out of disk, and nothing said so",
        "fixed": [
            "<b>“Tracking could not be saved” meant the disk was full.</b> "
            "The volume hit 100%, and SQLite cannot write to a full disk — "
            "so every write failed, and each one surfaced as whatever "
            "sentence its caller had ready. The tracking card had that one. "
            "Nothing was wrong with tracking.",
            "<b>The retention policy was never running.</b> A row is kept "
            "for every outbound provider call — about two thousand an hour "
            "— and they are meant to be dropped after fourteen days. The "
            "code to do it has existed since the table did, with a test "
            "covering it, and nothing ever called it. There is a "
            "<code>prune()</code> in the worker, but it is a different "
            "function on a different table, so the gap looked filled.",
            "<b>The write-ahead log is folded back in at boot.</b> Its "
            "space is only reclaimed when no read is in progress, and this "
            "bot reads continuously, so the log could grow and never hand "
            "anything back.",
        ],
        "added": [
            "<b>/health now reports the disk</b> — room left, how full, and "
            "the size of the database and its log separately. A volume "
            "filled by the log rather than by data looks identical from "
            "outside and is fixed differently. This is the number that was "
            "missing while the bot spent a day failing every write.",
        ],
    },
    {
        "version": "2026.09.25.231",
        "headline": "The empty gaps on the Command Centre are gone",
        "fixed": [
            "<b>A short card no longer reserves the height of the tall one "
            "beside it.</b> A grid row is as tall as its tallest card, so "
            "every shorter card in that row left the difference as empty "
            "background — 314 pixels under New deployments, 305 under "
            "Alpha feed, 294 under System warnings. The cards are measured "
            "and placed now: two thirds of the page was covered by a card "
            "before, nine tenths is now, and it is 1,084 pixels tall where "
            "it was 1,526.",
            "<b>And the columns end level.</b> Placing each card in "
            "whichever column has the most room — what every masonry "
            "layout does — still left one column 430 pixels longer than "
            "the others, because the column chosen for the third card is "
            "chosen without knowing the tenth is the tallest. The "
            "assignment is searched now instead of guessed: the three "
            "columns finish within 39 pixels of each other.",
        ],
        "known": [
            "Nothing on the page moved, changed size or changed what it "
            "shows. Every panel is the one that was there, in the order "
            "you set under Customize — only the gaps between them closed.",
        ],
    },
    {
        "version": "2026.09.25.230",
        "headline": "The Command Centre is back to the layout it had",
        "changed": [
            "<b>Everything done to this page over the last four releases "
            "has been undone.</b> The four operations panels, the one-line "
            "status strip that replaced them, the card packer, the "
            "one-line form for a panel with nothing to report and the "
            "raised row counts are all gone. It is the page it was before "
            "any of it, panel for panel.",
            "<b>Operations lives on its own page.</b> Everything those "
            "blocks showed — what needs you, coverage, alert delivery, "
            "self-heal — is on Operations, which is where it was always "
            "rendered in full.",
        ],
        "known": [
            "One fix from those releases is kept, and it is not about this "
            "page: a stat grid used by Operations, Incidents, Dashboard "
            "QA, Notifications, Providers and Settings was asking for a "
            "style that had never been written, so its cards stacked one "
            "per row instead of sitting side by side.",
        ],
    },
    {
        "version": "2026.09.25.229",
        "headline": "The Command Centre shows more, not less",
        "changed": [
            "<b>Nothing is summarised away any more.</b> Two releases ago "
            "a panel with nothing to report shrank to a single grey line. "
            "That was the wrong answer to “too much empty space” — a page "
            "with less on it is emptier, not fuller — and it is gone. "
            "Every panel shows its own content again.",
            "<b>More rows everywhere.</b> Live alerts 8 → 15. Deployment "
            "alerts 6 → 12. Wallet opportunities 5 → 10. Alpha feed 8 → "
            "15. Recent activity 12 → 25. Nothing on the page hides rows "
            "behind its own scrollbar: they are fetched so they can be "
            "read.",
            "<b>Tables get the width their columns need.</b> Deployment "
            "intel carries ten columns and takes the whole row; alerts, "
            "launchpads, providers, wallet opportunities and warnings take "
            "two. “7,210 / 23” and “8 of 10 funding traces could n…” were "
            "columns being cut off inside a 440-pixel card.",
            "<b>Provider health shows response time.</b> The average was "
            "already being sent to the page and thrown away.",
        ],
        "fixed": [
            "<b>The page scrolled sideways at 1280px.</b> A card asking "
            "for three columns in a two-column grid does not get clamped — "
            "it invents a third, 53 pixels wide, and overflows the window. "
            "Full-width now means the row, whatever it is made of.",
        ],
    },
    {
        "version": "2026.09.25.228",
        "headline": "The bottom of the Command Centre stops trailing off",
        "fixed": [
            "<b>Pinned and recent could grow taller than everything else "
            "put together.</b> Twelve recent entries and up to forty pins "
            "made it 483 pixels — nearly three times its neighbours — and "
            "because it is the last card, the column it landed in ran on "
            "alone past the other two. Both lists scroll inside the card "
            "now, so it is 312 pixels whatever you have been looking at.",
            "<b>Launchpad activity was taking two columns for a "
            "five-column table.</b> Deployment intel needs the room — it "
            "carries ten columns. Launchpads does not, and taking it "
            "inflated two of the three columns at once while the third was "
            "left holding a single card.",
        ],
        "known": [
            "Measured at 2000px wide: the empty gap at the foot of the "
            "page went from 402 pixels to 304, and the card area above it "
            "from 1,192 pixels to 952. Some unevenness at the bottom is "
            "what packed cards of different heights look like — the "
            "columns no longer end a third of a page apart.",
        ],
    },
    {
        "version": "2026.09.25.227",
        "headline": "The Command Centre is a page of answers again, not a "
                    "page of empty boxes",
        "changed": [
            "<b>The four operations panels are one line.</b> What needs "
            "you, coverage, alert delivery and self-heal took 671 pixels — "
            "a whole screen, above the alerts and deployments the page is "
            "for — to say “off”, “not configured” and three zeros. They are "
            "a single strip of linked facts now, 41 pixels. Nothing is "
            "lost: every number is one click away on Operations. If "
            "something genuinely needs you, it still becomes a full panel "
            "and it is still the first thing on the page.",
            "<b>A panel with nothing to report is a line, not a box.</b> "
            "“Nothing is degraded or blocked”, “no alert fired in this "
            "window”, “no provider was called in the last hour” — each was "
            "a 122-pixel card holding one grey sentence. The sentence is "
            "the same; the box is gone. A panel that could not READ its "
            "data still keeps the whole card, its age and its retry: a "
            "failed look is not a quiet system.",
            "<b>The cards pack.</b> A short card no longer reserves the "
            "height of the tall one beside it — 1,174 pixels of the grid "
            "was that gap. Measured at 2000px wide, the whole page is now "
            "1,768 pixels tall where it was 2,497. The order you set under "
            "Customize is preserved: each card goes in the column with the "
            "most room, never wherever there happens to be a hole.",
        ],
        "fixed": [
            "<b>A class the stylesheet had never heard of.</b> Nine places "
            "across six pages — Operations, Incidents, Dashboard QA, "
            "Notifications, Providers and Settings — asked for a grid "
            "called <code>kpis</code> that was never written, so their "
            "cards stacked one per row instead of sitting side by side. "
            "Alert delivery was 499 pixels tall to show four numbers.",
        ],
        "known": [
            "The operations layer failing to answer and the operations "
            "layer being switched off used to look identical on this page: "
            "both arrived as zeros. They are now different sentences, "
            "because a system nobody could read is not a quiet one.",
        ],
    },
    {
        "version": "2026.09.25.226",
        "headline": "The Command Centre lays out again, and stopped "
                    "claiming it knows nothing while it loads",
        "fixed": [
            "<b>Three quarters of the home page was empty.</b> The four "
            "operations panels — what needs you, coverage, alert delivery "
            "and self-heal — were all inside a single grid cell, so they "
            "stacked down one narrow column and left the rest of the row "
            "blank. They are four cells now; <i>Needs you</i> takes the "
            "full width, because it is the only one that can ask you to "
            "go and do something.",
            "<b>Every top number read UNKNOWN for the first few seconds "
            "of every visit.</b> Watches, alerts, deployments, wallets, "
            "tracking and health all printed the word for a missing "
            "reading while the request was still in flight — directly "
            "above their own footer saying <i>loading</i>. A number "
            "nobody has asked for yet is not an unknown one, and the card "
            "now says nothing until it has an answer.",
            "<b>The home page had quietly become three requests again.</b> "
            "The operations panels were fetching the Operations page's "
            "full document — every worker, the playbook catalogue, the "
            "whole producer registry — to show four rows of counters. "
            "They ride on the page's own response now, on a slower clock "
            "of their own, so opening the Command Centre costs one round "
            "trip fewer.",
        ],
    },
    {
        "version": "2026.09.25.225",
        "headline": "The dashboard now says where a slow click actually went",
        "added": [
            "<b>Click latency, on the Health page.</b> For the last "
            "twenty-five pages you opened: how long this browser took to "
            "draw it, how long the server took to answer, how many "
            "requests it made and how many came from memory. It says in "
            "words which half the time went to, because "
            "“the dashboard feels slow” has three different "
            "causes and they need completely different fixes.",
        ],
        "fixed": [
            "<b>The Alpha feed leaked a request on every redraw.</b> Its "
            "time window was recalculated from the clock each time the "
            "page re-rendered, and the live cache is keyed on the exact "
            "address — so every redraw asked the server again "
            "instead of reusing the answer it already had.",
            "<b>Three pages polled for a thing with no name:</b> a user "
            "page with no user, a scan page with no scan and an "
            "investigation page with no investigation each asked the "
            "server anyway, every minute or two, and could only ever get "
            "a not-found back.",
        ],
        "known": [
            "Measured on the way in: opening a page renders in about 20ms, "
            "while every request to the server costs roughly a quarter of "
            "a second before it does any work. Most of what a slow click "
            "costs is the server answering, not the dashboard drawing — "
            "the new panel shows the split on your own connection.",
        ],
    },
    {
        "version": "2026.09.25.224",
        "headline": "The alerts you already get can now be routed, and the "
                    "screen says which kinds can actually fire",
        "added": [
            "<b>Twenty-eight of the forty alert kinds now have a real "
            "source behind them.</b> Whale, fresh and dormant buys, large "
            "sells, repeat buying, clusters and coordination, new "
            "launches and high-value deployers, unusual funding, "
            "liquidity moves, behaviour changes, investigations and "
            "favorable scan evidence — each wired to the part of the bot "
            "that already produces it.",
            "<b>Settings → Notifications says which is which.</b> A kind "
            "with nothing behind it reads <i>no producer yet</i> instead "
            "of offering a switch that cannot fire, and Advanced names "
            "the module each live one comes from.",
        ],
        "fixed": [
            "<b>The dashboard was claiming nineteen kinds were live when "
            "none of them were.</b> The routing layer shipped last "
            "release with nothing connected to it — the intelligence "
            "existed and nothing carried it across — so every wallet, "
            "launch and investigation category was configurable and "
            "silent. The live/declared split is now derived from what is "
            "actually wired rather than written down by hand.",
            "<b>Five kinds of system problem could not be asked for "
            "separately.</b> Database trouble, a stalled worker, a queue "
            "backlog, a provider cooling down and a delivery failure all "
            "went out as one generic incident.",
        ],
        "known": [
            "<b>Twelve kinds still have no source, and say so.</b> Three "
            "of those are deliberate: a verified bundle is never claimed "
            "without same-block proof, a blocked launch is intelligence "
            "rather than an alert, and smart-money activity needs Nansen. "
            "The rest are honest gaps.",
            "<b>Routing is still off.</b> Turning it on for wallet or "
            "launch alerts while the existing gate is also sending means "
            "a room gets both cards — the operator guide says how to "
            "avoid that.",
        ],
    },
    {
        "version": "2026.09.25.223",
        "headline": "One dashboard, one place to say where alerts go, and a "
                    "bot that watches itself",
        "added": [
            "<b>Settings → Notifications.</b> One screen for where every "
            "kind of alert is delivered: pick a room, pick a preset, done. "
            "The rooms are the ones the bot is already in — there is "
            "nowhere to type a chat id and the server refuses one. "
            "<i>Where would this go?</i> answers, for any kind of signal, "
            "which rooms would get it and why the others would not, "
            "without sending anything.",
            "<b>Fewer, fuller messages.</b> Three whale buys on one token "
            "inside a few minutes now arrive as ONE card that says ×3, "
            "with the rest recorded so the count can be checked. A "
            "different token, a different kind of finding or a later "
            "window is still its own card.",
            "<b>It repairs a short list of things and proves it.</b> A "
            "worker that died, a queue held by one that died, a scan left "
            "open by a crash, a command menu that drifted, a webhook that "
            "lost its addresses. Every repair is checked afterwards, and "
            "an action nobody could verify is reported as <i>degraded</i> "
            "rather than as fixed.",
            "<b>A NEEDS YOU list that is meant to be empty.</b> Anything "
            "it cannot safely repair becomes an incident with the evidence "
            "attached — symptom, timings, the likely module, a suggested "
            "test — and nothing else fills that list.",
            "<b>It audits its own dashboard.</b> Every page, every tab, "
            "at phone, tablet and desktop width: overflow, blank panels, "
            "console errors, failed requests. <code>/qa</code> runs it and "
            "reports in one card.",
            "<b>/notifications, /ops and /qa</b> for admins.",
        ],
        "changed": [
            "<b>The sidebar went from fifty entries to fourteen.</b> Five "
            "groups, and everything else is a tab of one of them — same "
            "addresses, same search, one click instead of a scroll. "
            "Wallet Watchers, Wallet Candidates and Engine Investigations "
            "were each named the same as another page and now say which "
            "one they are.",
            "<b>The Command Centre answers four more questions:</b> does "
            "anything need me, is the bot still watching, where are alerts "
            "going, and did it fix anything.",
        ],
        "fixed": [
            "<b>Five pages were drawing the wrong icon</b> — Learning, "
            "Model Lab, Case Lab, All Patterns and Anomalies all showed a "
            "bullseye, because the icon they asked for had never been "
            "drawn and the fallback made it look deliberate.",
            "<b>One background worker was invisible from outside.</b> The "
            "wallet-history worker's handle was only ever a local, so "
            "nothing could see whether it was alive — found by the new "
            "worker list on its first read of production.",
        ],
        "known": [
            "All of it ships <b>switched off</b>. Nothing is routed, "
            "repaired or audited until the switches are turned on, and "
            "existing wallet and deployment alerts are untouched either "
            "way — they use the gate they have always used.",
            "The dashboard audit needs a real browser for the visual half. "
            "Without one it says so rather than passing: "
            "<code>python -m ops.qa_agent</code> runs it from a PC.",
        ],
    },
    {
        "version": "2026.09.25.221",
        "headline": "You can ask the bot to investigate something from the "
                    "dashboard",
        "added": [
            "<b>An Investigate button on the Investigations page.</b> Pick "
            "token or wallet, pick a chain, paste an address, press it. "
            "Leave <i>As of</i> empty to ask about now, or set it to ask "
            "about a past moment — everything is then bounded to what "
            "the bot knew then, and a time in the future is refused rather "
            "than answered.",
            "<b>It says what actually happened.</b> A refusal shows the "
            "reason rather than the word “failed”; asking about "
            "a moment already covered opens the existing reading instead of "
            "making a second one; and queueing while the agent is switched "
            "off says so rather than showing a tick.",
        ],
        "fixed": [
            "<b>The page could show investigations and not start one.</b> "
            "The only way to give the agent a subject was a command line, "
            "which is a gap in the page rather than something you should "
            "have had to work around.",
        ],
    },
    {
        "version": "2026.09.25.220",
        "headline": "A model can no longer be scored on the data it learned "
                    "from",
        "fixed": [
            "<b>Checking a model against examples it had already learned "
            "from counted as a real test.</b> It is the oldest mistake in "
            "the subject and the numbers look excellent when you make it. "
            "Only predictions about things that happened AFTER the model "
            "was built now count as evidence, and the one condition that "
            "asks for that will not pass without them.",
            "<b>Predictions already recorded are kept and labelled</b> as "
            "what they are — learned from, seen at the time, or "
            "genuinely new. Nothing was deleted and nothing was rewritten.",
        ],
        "added": [
            "<b>The model page now shows the two apart.</b> How many "
            "predictions were about things the model had already seen, how "
            "many were genuinely new, and how many of those have a result "
            "yet. With nothing new to show it says so in those words "
            "rather than showing a count that reads like a pass.",
        ],
        "known": [
            "<b>Still nothing can be switched on without you.</b> "
            "Unchanged: no automatic approval, nothing that changes an "
            "alert, no trading.",
        ],
    },
    {
        "version": "2026.09.25.219",
        "headline": "The bot can now build a model properly \u2014 and nobody "
                    "but you can switch one on",
        "added": [
            "<b>A dataset is now a frozen list of examples rather than a "
            "search.</b> Before, \u201cthe data we trained on\u201d meant "
            "whatever was in the store that morning, so two runs a week "
            "apart used different examples and nothing recorded that they "
            "differed. A dataset version now names its exact rows and can "
            "be checked later against them.",
            "<b>Every model is measured three separate ways.</b> Against "
            "unseen tokens, against a later period, and against both at "
            "once \u2014 and always beside a dumb comparator, because a "
            "number with nothing to be better than is not a result.",
            "<b>A model can be replayed over history it was not fitted "
            "on.</b> It reads only what was known at each moment, and it "
            "reports how much of its apparent skill came from seeing the "
            "same few wallets over and over.",
            "<b>A Model Lab page</b> showing datasets, candidates, the "
            "three measurements, the replay, drift, and exactly which "
            "conditions a model has and has not met.",
        ],
        "changed": [
            "<b>Nothing fits a model by itself any more.</b> The daily "
            "automatic fit is switched off until you turn it on. Everything "
            "already built is untouched.",
            "<b>Drift is now watched and reported, and never acted on.</b> "
            "If the world moves under a model, the page says so and "
            "suggests you might want a fresh dataset. Nothing retrains.",
        ],
        "known": [
            "<b>Nothing here changes an alert, and cannot.</b> Even an "
            "approved model is only allowed to be READ \u2014 by an "
            "investigation, or on a page. Letting one change what the bot "
            "sends needs a separate decision that this release "
            "deliberately does not offer.",
            "<b>Approving a model takes you.</b> No background job and no "
            "page can do it, every approval records who did it and what "
            "they were shown, and a rejected model does not come back.",
            "<b>There is not enough matured data yet to train anything on "
            "production.</b> That is the expected answer and it is "
            "reported as one, not hidden.",
        ],
    },
    {
        "version": "2026.09.25.218",
        "headline": "Looking back at a past moment now really means that moment",
        "fixed": [
            "<b>An investigation of a past moment could still be decided "
            "using today's figures.</b> It gathered the right evidence "
            "carefully and then weighed it against the present — so the "
            "page said one thing and the conclusion rested on another, with "
            "nothing to show it. The conclusion now uses only what the "
            "investigation itself found.",
            "<b>Three more places were reading the present.</b> How many "
            "tokens a deployer had launched, notes written by hand about a "
            "token, and the token's own details all ignored the moment being "
            "asked about. Each now answers about that moment, or says it "
            "cannot.",
            "<b>What happened afterwards can no longer reach the "
            "conclusion.</b> It is still recorded and still shown — "
            "beneath the decision, where it belongs.",
        ],
        "added": [
            "<b>Investigations now show what followed them.</b> Eight time "
            "windows, each with how it was measured and how much it rests "
            "on. There is no tick and no cross: that would need a rule "
            "about what counts as being right, and nobody has written one.",
            "<b>A finished measurement is never re-done.</b> Once a window "
            "has closed the answer cannot improve, and the original "
            "conclusion is never edited afterwards.",
        ],
    },
    {
        "version": "2026.09.25.217",
        "headline": "The bot can now investigate something and show its working",
        "added": [
            "<b>An investigation writes down what it read, what it could "
            "NOT read, and what follows from both.</b> Every number on the "
            "page can be opened to see where it came from and when. It is "
            "switched off, and it cannot send an alert.",
            "<b>What it could not find out is a column of its own.</b> A "
            "thing the bot could not check is never quietly counted "
            "against a token — it lowers the coverage figure shown "
            "beside every conclusion instead.",
            "<b>It checks itself before concluding.</b> Twelve questions, "
            "including whether it used anything it only learned later. A "
            "failed check withdraws the conclusion rather than adding a "
            "warning nobody reads.",
            "<b>Where two sources disagree, both are shown.</b> Nothing is "
            "averaged and neither wins for being newer or paid for.",
            "<b>Every investigation is bounded.</b> A fixed number of "
            "lookups and a time limit, and it says which limit stopped it "
            "— so \"nothing found\" and \"stopped looking\" are "
            "never the same answer.",
        ],
        "fixed": [
            "<b>Alerts, scans and everything already working are "
            "untouched.</b> The new layer only reads, runs on its own, and "
            "can be deleted without the bot noticing.",
        ],
    },
    {
        "version": "2026.09.25.216",
        "headline": "The outside service now refuses a call it cannot pay for",
        "fixed": [
            "<b>The first real calls showed what one costs.</b> Asking "
            "about a whole page of holders is cheap; asking about a single "
            "wallet on its own costs twenty times as much for a twentieth "
            "of the answer. The bot now knows the real price of each "
            "question, prefers the cheap one, and refuses an expensive "
            "call before making it rather than after it fails.",
            "<b>It reads the balance from the service itself.</b> Running "
            "out of credit used to look like the service not covering a "
            "chain — two very different problems. It is now reported "
            "as what it is, and the bot stops asking instead of repeatedly "
            "being turned away.",
            "<b>A daily spending limit is on by default.</b> Set to the "
            "free allowance, so an account nobody has configured cannot "
            "quietly spend past it.",
        ],
    },
    {
        "version": "2026.09.25.215",
        "headline": "An optional second opinion on wallets and tokens",
        "added": [
            "<b>The bot can now ask an outside intelligence service about "
            "the wallets and tokens it is looking at.</b> It is switched "
            "OFF, and nothing happens until it is switched on deliberately "
            "— it is the first paid data source here, so a key sitting "
            "in the settings is not enough to start it spending.",
            "<b>Outside information is kept beside this bot's own, never "
            "mixed into it.</b> Where the two disagree you see both answers, "
            "the gap and when each was taken. Nothing is averaged, and the "
            "outside answer never wins for being newer.",
            "<b>It adds evidence to a scan reading and cannot change the "
            "verdict.</b> A reading still rests on what this bot saw for "
            "itself; the outside service can only add to what is shown "
            "beneath it.",
            "<b>A cost page that never guesses.</b> Requests, what was "
            "answered from memory instead, and the exact credit each call "
            "was quoted — with no dollar figure anywhere, because the "
            "rate depends on a plan the bot cannot read.",
        ],
        "fixed": [
            "<b>Alerts, scans and everything already working are "
            "untouched.</b> The new layer runs on its own and can be "
            "deleted entirely without the bot noticing.",
        ],
    },
    {
        "version": "2026.09.24.214",
        "headline": "A scan that never finished no longer gets a time it happened",
        "fixed": [
            "<b>A scan that never finished was being dated from when it "
            "started.</b> Everything it had not managed to find out yet "
            "would then read as though it had been known from the "
            "beginning. An unfinished scan now has no timestamp at all, "
            "which is the honest answer, and the bot refuses to file a "
            "reading against one.",
        ],
        "added": [
            "<b>You can now check that the bot has caught up.</b> The "
            "health page says how many of the scans on record still need "
            "re-reading under the current rules, so \"it has finished\" and "
            "\"it never started\" no longer look the same from outside.",
            "<b>The coverage page now separates what can be recovered from "
            "what only improves from here.</b> Some missing evidence was "
            "written down at the time and merely unread, so re-reading "
            "recovers it. The rest can only fill in as the bot observes "
            "new activity, and the page no longer lets the second be read "
            "as the first.",
        ],
    },
    {
        "version": "2026.09.24.213",
        "headline": "The reading improvements now reach the scans already on record",
        "fixed": [
            "<b>Yesterday's improvements were only reaching new scans.</b> "
            "The three kinds of evidence the bot had been silently missing "
            "were fixed, but the fix was never applied to the scans already "
            "on record — it is reading them again now. Nothing is being "
            "invented: that evidence was written down at the time and "
            "simply never read, and the original readings are kept beside "
            "the new ones rather than replaced.",
        ],
    },
    {
        "version": "2026.09.24.212",
        "headline": "The bot now checks what its own readings were followed by",
        "added": [
            "<b>What each scan reading was followed by, side by side.</b> "
            "For every scan it has read, the bot now records what happened "
            "afterwards next to what it said at the time — as a separate "
            "record, so the original reading can never be quietly improved "
            "once the answer is known.",
            "<b>Every figure comes with how many it is based on.</b> A "
            "median over eleven scans and one over eleven hundred are "
            "different claims, and groups too small to compare are shown "
            "and left uncompared rather than being turned into a "
            "percentage.",
            "<b>Three kinds of evidence it was silently never finding.</b> "
            "How early the holders got in, who had funded them, and whether "
            "they were connected to each other came back blank on every "
            "single scan — two of them because the bot was checking the "
            "wrong address. It now reads what it had already recorded.",
        ],
        "fixed": [
            "<b>It was not recording when it learned about a transfer.</b> "
            "The column existed and nothing ever wrote to it, so a transfer "
            "the bot read months later was indistinguishable from one it "
            "watched happen. New transfers and new links now record both "
            "when they happened and when the bot first saw them.",
        ],
        "known": [
            "Nothing here changes an alert, and there is no setting that "
            "would let it. Threshold experiments are recorded and never "
            "applied.",
            "Older transfers and links have no record of when the bot "
            "learned them, and none is invented for them — they stay "
            "unusable for describing a past moment. That fills in going "
            "forward only.",
            "There is no accuracy number anywhere, because 'right' is not "
            "defined for a price move without first picking a threshold, "
            "and picking one would make the answer up.",
        ],
    },
    {
        "version": "2026.09.24.211",
        "headline": "Every scan is now something the bot can learn from",
        "added": [
            "<b>A scan is now kept as an observation</b> — whichever way you "
            "ran it, and whether or not it found anything. No notable "
            "wallet, a token nothing would answer for, a boring result: all "
            "of them are a record of somebody looking, and none of them is "
            "counted as a bad result.",
            "<b>Each scan gets a reading, frozen at the time.</b> Nine "
            "separate lines of evidence — the market, the liquidity, the "
            "wallets, how early they got in, the deployer, the funding, the "
            "connections between holders, whether it could be read at all, "
            "and how much of that was answerable. Never one score, and "
            "never a recommendation.",
            "<b>A Case Lab.</b> Paste a list of contracts you already know "
            "about and the bot says what it actually holds on each one: "
            "enough to learn from, enough to study, or nothing at all. Your "
            "note about a token is recorded as your claim, with your name "
            "and the time you made it.",
            "<b>Cluster membership now records when it was seen.</b> Until "
            "now the row had no timestamp at all, so nothing could say when "
            "a wallet joined a group.",
        ],
        "known": [
            "Your scan works exactly as it did. Nothing was added to the "
            "card, nothing new is sent, and the reading lives in the "
            "dashboard rather than in the chat.",
            "None of this changes an alert, and there is no setting that "
            "would let it.",
            "A note you write about a token is never used to describe that "
            "token at an earlier moment — it says what you know now, and "
            "the bot keeps the two apart.",
            "Most contracts handed to the Case Lab cannot become training "
            "data: either the bot never saw them, or it only saw them after "
            "you already knew how the story ended. It says which.",
        ],
    },
    {
        "version": "2026.09.24.210",
        "headline": "RayTrack now keeps a record of what it knew, and when",
        "added": [
            "<b>The bot now writes down what it knew at the moment of each "
            "thing it noticed</b> — and, once enough time has passed, what "
            "happened afterwards. Not what it knows today about that "
            "moment: what was actually on its own records at the time.",
            "<b>Results are only counted once the clock has run out.</b> "
            "Eight windows, from five minutes to seven days. A window that "
            "has not closed is reported as not closed, and a token nothing "
            "would quote is reported as unquotable — neither is written "
            "down as a flat result.",
            "<b>A Learning section in the dashboard, under Autonomous.</b> "
            "What has been recorded, how much of it is usable, which "
            "records can be placed in time at all, and the table of what a "
            "measurement is and is not allowed to read.",
        ],
        "known": [
            "Nothing here changes a single alert, and nothing can. There is "
            "no setting that would let it — the state a model would need in "
            "order to be switched on does not exist.",
            "Most of what has been recorded so far cannot be learned from "
            "yet: either too little was known at the time, or the windows "
            "have not closed. The page says which, rather than counting it "
            "as a result.",
            "Trades recorded before last week cannot say when the bot "
            "learned them, so they are left out of anything measured this "
            "way rather than being treated as though it knew them all "
            "along. That fills in going forward only.",
        ],
    },
    {
        "version": "2026.09.24.209",
        "headline": "A page for whether the records can be trusted",
        "added": [
            "<b>A Data Foundation page, under Autonomous.</b> The Patterns "
            "pages say what the bot has noticed; this one answers the "
            "question that comes first — is the record it noticed it from "
            "sound? The relationship graph, what it saw against what it "
            "decided, how much of the history it actually watched happen, "
            "how many results are ripe enough to read, and whether the "
            "queue is draining.",
            "<b>Every label on it is a decision, not a result.</b> A token "
            "held back for thin liquidity is a rule declining to look — it "
            "is not a token that did badly, and the page says so on every "
            "row rather than once in a footnote.",
            "<b>/health now says how far the transfer repair has got</b>, so "
            "a repair that has finished can be told apart from one that "
            "never started.",
        ],
    },
    {
        "version": "2026.09.24.208",
        "headline": "The records the bot learns from now agree with each other",
        "fixed": [
            "<b>An exchange deposit and a wallet being funded BY an exchange "
            "were marked the same way.</b> One flag answered two different "
            "questions, so anything built on it was quietly wrong in one "
            "direction or the other. Each end of a transfer is now recorded "
            "on its own, and the transfers already stored are being "
            "corrected in the background.",
            "<b>Wallets funded by the same source were never actually "
            "linked.</b> The rule for it existed and nothing ever ran it, so "
            "that half of the picture was empty rather than absent. It now "
            "runs, and only draws a link where the shared source is small "
            "enough to mean something — a wallet that funds hundreds relates "
            "nobody.",
            "<b>Investigations the bot had looked at but could not finish "
            "were never closed</b>, so the queue grew and old questions "
            "crowded out new ones. They now expire, and urgent work keeps "
            "room at the front of the queue even when the queue is full.",
        ],
        "changed": [
            "<b>The bot now records when it LEARNED something as well as "
            "when it happened.</b> Backfilled history used to be "
            "indistinguishable from what the bot watched live, which made "
            "anything measured from it flattering and untrue.",
            "<b>What it decided NOT to alert on is now part of the record.</b> "
            "Learning only from what was sent teaches that everything works; "
            "the tokens that were filtered, watched or found short of "
            "evidence are now counted too, with the reason each one was "
            "held back.",
            "<b>A result is only graded once enough time has passed.</b> A "
            "24-hour outcome for an alert sent an hour ago is now reported "
            "as not yet mature rather than as a poor result.",
        ],
        "known": [
            "No pattern is acting on anything. Everything the Patterns "
            "section found is still being watched rather than used, and "
            "nothing it says has changed a single alert.",
            "The relationship graph and the corrected transfer flags fill in "
            "over the hours after this release, a slice per cycle, rather "
            "than all at once.",
        ],
    },
    {
        "version": "2026.09.24.207",
        "headline": "RayTrack now looks for patterns in its own records",
        "added": [
            "<b>A new Patterns section in the dashboard.</b> It reads the "
            "records the bot already keeps and looks for combinations that "
            "keep happening — then measures what happened afterwards "
            "against every other alert in the same window. Overview, all "
            "patterns, candidates, archetypes and anomalies, grouped under "
            "Autonomous.",
            "<b>Every claim comes with its sample.</b> A combination seen six "
            "times and one seen six hundred times never look alike: the "
            "number of observations, how many were actually graded, and the "
            "evidence band are on every row.",
            "<b>Behavioural archetypes.</b> Early buyer, profit taker, fast "
            "exiter, long holder, bot-like and so on — granted from the "
            "tails of this store’s own distribution rather than from a "
            "number somebody picked, and a wallet carries every trait it "
            "earns rather than being forced into one box. Most earn none.",
            "<b>Anomalies, measured against the entity itself.</b> A $50,000 "
            "buy is routine for one wallet and unprecedented for another, so "
            "each one is compared with its own history — and a wallet "
            "the bot has barely seen is reported as unknown rather than as "
            "normal.",
            "<b>“Have we seen this before?”</b> Given what is true "
            "of a wallet or a token now, it finds past cases that shared "
            "those traits and shows how they turned out, with the shared "
            "traits listed so the resemblance can be argued with.",
        ],
        "changed": [
            "<b>Nothing it finds can act on its own.</b> A discovered "
            "pattern has to hold up on wallets it was never fitted to, and "
            "then you have to switch it on by hand. Even then it only adds "
            "evidence to something already being looked at — it cannot "
            "send you anything by itself.",
            "<b>It never looks at the future.</b> Every measurement is taken "
            "from what was known at the time, and the result is read from "
            "afterwards. A pattern built the other way round looks "
            "excellent and means nothing.",
            "<b>/health now says how much there is to learn from</b>, so a "
            "quiet Patterns page can be told apart from an empty store.",
        ],
    },
    {
        "version": "2026.09.24.206",
        "headline": "The engine now stops when it has used its time",
        "fixed": [
            "<b>Re-examining its queue could hold everything else up for half a minute.</b> The work takes ten times longer against the live store than against a local one, so a fixed number of checks per round was safe in testing and far too many in production. It now works until its time is up and stops, leaving the rest of the queue exactly where it was — so the webhook and the dashboard are not waiting behind it.",
        ],
    },
    {
        "version": "2026.09.24.205",
        "headline": "The engine was taking on more than it could read",
        "fixed": [
            "<b>It opened four times more investigations than it could look "
            "at.</b> Nothing was lost and no single pass was wrong, which is "
            "why it only showed up once it was running: the queue grew by "
            "nineteen every pass until five thousand were waiting and the "
            "oldest had been sitting for over an hour. It now stops taking on "
            "new candidates while it is behind, and retires ones nobody "
            "managed to look at inside six hours — saying so on the row "
            "rather than dropping them.",
            "<b>A pass could hold everything else up for seventeen "
            "seconds.</b> The first pass after a restart reads every source "
            "at once, and while it did, the webhook and the dashboard waited. "
            "It now steps aside between sources, and asks for what it needs "
            "about a page of deployments in one question instead of three "
            "per row.",
        ],
    },
    {
        "version": "2026.09.24.204",
        "headline": "The engine now watches wallets, funding and clusters too",
        "added": [
            "<b>Six more things it watches on its own.</b> It already found "
            "new pools; it now also notices new deployments and who made "
            "them, whale, fresh and dormant wallets buying, funding between "
            "wallets, liquidity moving on tokens it already follows, wallets "
            "and clusters moving together, a wallet breaking its own trading "
            "habits, and one of its own past signals moving. All of it comes "
            "from records the bot already keeps — it asks no provider for "
            "anything, so it cannot slow down wallet history or deployments.",
            "<b>It can send you a card now, if you switch it on.</b> A "
            "confirmed finding is written to the same alert ledger as every "
            "other alert, graded on the same horizons, and sent to you and "
            "nobody else. The card leads with what happened — who, which "
            "token, what they did, how much, at what market cap — and puts "
            "the reasoning underneath. Still off by default.",
            "<b>One card per subject per six hours.</b> A finding that gets "
            "re-opened cannot put the same token back on your phone a minute "
            "later.",
        ],
        "fixed": [
            "<b>A wallet nothing is known about is no longer counted as an "
            "ordinary one.</b> It is reported as unknown, which is a "
            "different thing and the whole point of the distinction.",
            "<b>Buyers were missing from every token the engine found "
            "itself.</b> It was reading only wallets a scan had already seen, "
            "so a pool nobody had scanned looked as though nobody had bought "
            "it — which meant it could open an investigation and never "
            "confirm one.",
            "<b>Findings were being recorded without the price they would be "
            "graded against</b>, so every outcome would have matured and "
            "measured nothing.",
        ],
        "changed": [
            "<b>Every watcher now shows where it has got to.</b> The five "
            "per-chain pool rows were retired — nothing ran them, so they sat "
            "there looking active with an empty cursor — and the ones that "
            "remain show their real position, when they last ran and when "
            "they run next.",
        ],
    },
    {
        "version": "2026.09.24.203",
        "headline": "The new engine was working too hard doing nothing",
        "fixed": [
            "<b>The autonomous engine ran about once a second instead of "
            "every twenty.</b> When gathering evidence failed, the "
            "investigation was left due immediately instead of being given "
            "another time to try, so the same handful came back on every "
            "pass. A failed look now waits fifteen minutes and says what went "
            "wrong, and only genuinely new activity makes the engine skip its "
            "normal wait.",
        ],
    },
    {
        "version": "2026.09.24.202",
        "headline": "RayTrack can now look for things on its own",
        "added": [
            "<b>A new Autonomous Intelligence section in the dashboard.</b> "
            "Everything the bot decides to look at by itself lives there — "
            "Engine, Watchers, Events, Investigations, Signals and Engine "
            "Health — grouped on its own so the rest of the dashboard is "
            "unchanged.",
            "<b>It finds pools without being asked.</b> No /scan needed: it "
            "reads the pool feed the bot already runs, decides which launches "
            "are worth a look, and opens an investigation into those. "
            "Everything it turns down is recorded with the reason, so you can "
            "see what it passed over and why.",
            "<b>An investigation gathers evidence over time instead of "
            "starting over.</b> When the evidence is too thin to conclude, it "
            "schedules another look rather than throwing the candidate away, "
            "and keeps a timeline of what changed between looks.",
            "<b>A launchpad is only named when there is proof.</b> A token "
            "called PUMPKING was not launched on Pump.fun, and a swap routed "
            "through Jupiter says nothing about where a token came from. "
            "Without real evidence it says so rather than guessing.",
            "<b>It cannot message you yet, on purpose.</b> The engine decides; "
            "sending stays with the existing alert gate and is switched off "
            "until you turn it on, so you can read its verdicts on the "
            "dashboard first.",
        ],
        "changed": [
            "<b>Nothing you use depends on it.</b> Every command, watch and "
            "card works exactly as before with the engine switched off — "
            "there is a test that proves it.",
        ],
    },
    {
        "version": "2026.09.23.201",
        "headline": "The wallet page tells you why, instead of looking broken",
        "fixed": [
            "<b>A holding could show more than 100% of the portfolio.</b> One "
            "read \"168% of valued\". The holdings are re-valued at the "
            "newest price but the total they were divided by was the older "
            "balance read, so anything that had gone up since showed an "
            "impossible share — and the wallet's total could come out lower "
            "than a single thing it held. The shares now add up to 100%, and "
            "both totals are shown when they differ.",
            "<b>The chain's own coin was marked NOT MEASURED.</b> SOL — and "
            "every stablecoin — read as though something had failed to "
            "collect its cost, when there is no cost to collect: it is what "
            "trades are paid with. Those rows now say NOT APPLICABLE.",
            "<b>Cells told you to press Refresh where Refresh does nothing.</b> "
            "Entry MC and MC now said \"press refresh\" on rows the refresh "
            "is written to skip.",
            "<b>A token nobody will price was labelled STALE</b>, as if a "
            "reading had gone old, when no reading exists at all. It now says "
            "UNAVAILABLE.",
            "<b>A holding could show a live price and a cost and still say "
            "its profit was NOT MEASURED.</b> Three different freshness rules "
            "were being applied to one row.",
        ],
        "added": [
            "<b>Every period now says why it shows what it shows.</b> Reported "
            "with three screenshots: 5D, 30D and 90D were identical. They were "
            "right — the wallet had one trade, 13 hours old, so every period "
            "contains exactly it — and the sentence explaining that was being "
            "worked out and then thrown away before it reached the screen. "
            "Unrealised also says it is valued now, so it is clear why it does "
            "not move when you change the period.",
            "<b>A total that leaves something out says \"at least\"</b>, and "
            "a holding whose buys were all unpriceable now says that, rather "
            "than reading as though nobody had looked.",
        ],
    },
    {
        "version": "2026.09.23.200",
        "headline": "Wallets get their category, and deployment alerts get graded",
        "added": [
            "<b>/walletcheck now tags the wallet</b> — 🐋 WHALE, 💰 RICH, "
            "🛌 DORMANT, 🌱 FRESHIE — using the same bands as Discovery and "
            "the dashboard, so the three never disagree. A wallet that is "
            "both says both. A wallet that is none of them is left untagged "
            "rather than given a label that means nothing, and a dormant "
            "wallet shows how long it has been quiet so the tag has its "
            "evidence beside it.",
            "<b>Deployment alerts are measured like every other alert.</b> "
            "They were the half of the alerts nobody was grading — no "
            "horizons, no outcome, no way to ask whether they were any good. "
            "Only alerts that actually sent are graded.",
            "<b>Every score now records which model produced it</b>, so a "
            "change to the scoring weights can be told apart from what came "
            "before it. Without that, every result sits in one pile and no "
            "change can ever be judged.",
        ],
    },
    {
        "version": "2026.09.23.199",
        "headline": "See what the intelligence engine is holding",
        "added": [
            "<b>/health now counts what the intelligence engine holds</b> — "
            "wallet profiles, funding clusters and relationships. Yesterday's "
            "two new background passes had no way to be seen: one that is "
            "switched off and one that is running and finding nothing look "
            "exactly the same from outside, and a zero here is the answer to "
            "why a column is showing a dash.",
        ],
    },
    {
        "version": "2026.09.23.198",
        "headline": "Phase 1: the bot starts remembering what it learns",
        "added": [
            "<b>Wallet profiles are built in the background now.</b> The "
            "scoring engine has always had three axes and one of them — what "
            "kind of trader the wallet is — was blank on nearly every alert, "
            "because nothing ever built a profile unless you pressed the "
            "button on the dashboard. A bounded pass now builds them while "
            "nothing else is waiting, and it costs no API call.",
            "<b>Funding clusters are recorded.</b> RayTrack has known how to "
            "group the wallets one funder created since the intelligence "
            "engine landed, but nothing ever asked it to — the cluster tables "
            "were empty. They are written now, with the same refusals: an "
            "exchange is not a cluster, and neither is a funder with a crowd "
            "behind it.",
        ],
    },
    {
        "version": "2026.09.23.197",
        "headline": "Phase 1: the correctness layer under the intelligence loop",
        "fixed": [
            "<b>Every Solana wallet relationship was written where nothing "
            "could read it.</b> Addresses were lower-cased before storing, "
            "which is right for Ethereum and destroys a Solana address "
            "— so the connection between two Solana wallets was recorded "
            "and then never found again, and the wallet page said there was "
            "no relationship when there was one.",
            "<b>Two kinds of relationship strength were being stored in one "
            "column on different scales</b>, so the strongest evidence sorted "
            "last. One scale now.",
            "<b>Exchange-funded wallets were being called a bundle.</b> One "
            "of the two bundle detectors had no exchange exclusion, so "
            "wallets that merely withdrew from the same exchange were "
            "reported as acting together.",
            "<b>Alert outcomes were under-counted.</b> Six places asked for "
            "graded alerts using a spelling that misses the older rows, so "
            "win rates and medians were measured over less than the bot "
            "actually holds.",
            "<b>A token could be stored twice under two spellings</b> on "
            "Ethereum, Base, BNB and Robinhood — once from the pool feed and "
            "once from the mint scanner — and a tracking subscription could "
            "be created twice for the same token.",
        ],
        "changed": [
            "A provider error can no longer carry a second API key into the "
            "logs where only the first was being removed.",
        ],
    },
    {
        "version": "2026.09.23.196",
        "headline": "Cards with cents in them stopped arriving, and the idle providers now work",
        "fixed": [
            "<b>A card with any amount under a dollar in it never arrived.</b> "
            "Amounts below $1 were written as <code>&lt;$1</code>, and "
            "Telegram reads that as the start of a tag called <code>$1</code> "
            "— so it refused the whole message rather than the one line. From "
            "the outside that is a button that does nothing. Seen twice in "
            "five minutes on the last release; every card is checked for it "
            "now.",
        ],
        "added": [
            "<b>Wallet histories no longer wait hours for a free slot.</b> "
            "Reading a Solana wallet's past is paced so it cannot disturb the "
            "alert stream, and once that hour's pages were spent every queued "
            "wallet simply waited — 51 of them, the oldest for seven and a "
            "half hours. Those reads now go to Zerion and Alchemy, which were "
            "sitting completely unused, so the queue keeps moving all day.",
            "<b>Better entry prices as a result.</b> Zerion returns each "
            "transfer with what it was worth at the time, so wallets read "
            "that way get their entry priced instead of showing "
            "<i>not priced</i>.",
            "<b>And those providers stop before their daily limit</b>, so a "
            "wallet nobody could read today waits for tomorrow instead of "
            "being marked unreadable.",
            "<b>Wallets with no history at all are read first.</b> The "
            "hour's reading was going mostly to wallets that already had "
            "some, so 42 wallets with nothing sat waiting behind 95 getting "
            "deeper — one page on an empty wallet fills a row of the table, "
            "the ninth page on a full one fills none.",
            "<b>Wallet histories are read twice as fast.</b> The hourly "
            "pace for background reads was set conservatively and never "
            "revisited; Helius is refusing 0.4% of calls, so it is now 40 "
            "pages an hour instead of 20.",
            "<b>Four of these release notes never reached you.</b> The notes "
            "for 22 September (.177, .179, .182 and .189) each wrote "
            "<i>P&amp;L</i> with a bare &amp;, which Telegram cannot parse, "
            "so it refused those messages whole and nothing said so. Every "
            "release note is now checked before it is written.",
        ],
    },
    {
        "version": "2026.09.23.191",
        "headline": "Repository cleanup",
        "fixed": [
            "A release note from September 16 listed six improvements twice "
            "over — one list overwrote the other, so six of them were never "
            "announced. Both are kept now.",
        ],
        "changed": [
            "Housekeeping only, nothing you use changes: four dead scripts "
            "removed (one of them would have broken every watch if it were "
            "ever run), two unused packages dropped, stale unused imports "
            "cleared, and the docs corrected where they described the old "
            "wallet list as the alert feed.",
            "Provider lookups now reuse one connection each instead of "
            "opening a new one per call.",
        ],
    },
    {
        "version": "2026.09.22.190",
        "headline": "Every card in the same layout; tracked alerts event-first",
        "changed": [
            "<b>Tracked-wallet buy and sell alerts lead with the trade</b>: "
            "amount, tokens and the entry (or exit) market cap on the second "
            "line, then the addresses, then the position and P&amp;L in one box.",
            "<b>Conviction (cluster) alerts</b>: one row per buyer with its size "
            "and time, no tier letters, full addresses folded to copy.",
            "/watchlist, /dormantlist (each wallet now shows when it was last "
            "active, when it woke and when it bought), /settings (values in "
            "words: \"1 SOL\", \"Off\"), /deployintel, /deployerstatus, the daily "
            "report and deployment alerts use the same sectioned layout.",
            "Dashboard: Refresh now also refreshes the Discovery page, keeping "
            "the open run, tab and window.",
        ],
        "fixed": [
            "A tracked sell alert could carry an unescaped \"&amp;\" (P&amp;L) that "
            "Telegram may refuse.",
        ],
    },
    {
        "version": "2026.09.22.189",
        "headline": "Early buys priced, airdrops named",
        "fixed": [
            "<b>An early buy has an entry MC</b>: a wallet that bought on the "
            "launch curve — before the pool the price index covers existed — "
            "is priced from its own buy (the SOL it paid at that hour's SOL "
            "price). Its P&amp;L follows. Applies to new scans.",
        ],
        "changed": [
            "<b>Airdropped and transferred wallets are named</b>: 🪂 airdropped "
            "(one transaction to 3+ wallets) or received by transfer, with the "
            "sender — on the /scan holder card and in Discovery — instead of "
            "\"no entry priced\".",
            "Discovery's category tables show an <b>Also</b> column only with "
            "what distinguishes a wallet (rich, whale, dormant, freshie, "
            "airdropped) — no more \"no $20K+ seen\" on every row.",
        ],
    },
    {
        "version": "2026.09.22.188",
        "headline": "Discovery history reads: queued even while busy",
        "fixed": [
            "Past and new runs' wallets are queued for their history read on "
            "a steady schedule, even while older reads are running — before, "
            "they were only queued when nothing else was being read.",
        ],
    },
    {
        "version": "2026.09.22.187",
        "headline": "Discovery history reads: newest scans first",
        "fixed": [
            "A newly scanned run's wallets are read before older wallets' "
            "deeper reads, and they show as queued straight away — on the "
            "first start of the previous release the older reads took the "
            "hour's reading allowance and the new run waited.",
        ],
    },
    {
        "version": "2026.09.22.186",
        "headline": "Discovery reads every top wallet's history",
        "changed": [
            "<b>Every top wallet of every Discovery run gets its trade history "
            "read</b> — past runs too, newest first, and Telegram /scan runs "
            "as well as dashboard ones. Reads keep going deeper until they "
            "cover the 360-day window, at a steady hourly pace that leaves the "
            "alert feed alone.",
            "Until a wallet's history is in, its Record, RPNL and UPNL cells "
            "show what the scan already read, tagged with the source — GMGN's "
            "30-day record in the 30D view, or its own trades on this token — "
            "and a wallet being read says so instead of \"no trades recorded\".",
        ],
    },
    {
        "version": "2026.09.22.185",
        "headline": "Alert cards: short, with the detail folded",
        "changed": [
            "<b>Buy and top-up alerts fit on one screen</b>: the buy with its "
            "entry MC, the buyer (a short link), the CA, then a small box with "
            "the move since you started watching, the market, what the wallet "
            "is worth and both scores. Why it fired, the score's working, the "
            "30-day record, its position and its other holdings are in one "
            "Details block — tap to expand; nothing was removed. The tracking "
            "footer is one line.",
        ],
    },
    {
        "version": "2026.09.22.184",
        "headline": "/scan with a chart, cards in Telegram's own blocks",
        "changed": [
            "<b>/scan opens with a chart</b> of the token at the moment of the "
            "scan, large above the card. The card is sectioned — TOKEN, TOP "
            "HOLDERS, COORDINATION — the symbol opens the chart, and every "
            "caveat is folded into one Notes block you can expand. New buttons: "
            "📈 Chart and 📋 Copy CA.",
            "<b>Funding clusters show their share and their source</b>: the "
            "percentage of supply the cluster holds, and the common funder — "
            "how much SOL it sent, when, and whether it is the deployer or a "
            "holder itself. Short wallet links, the full addresses folded, and "
            "a 📋 Copy funder button.",
            "The holder cards and all four /walletcheck pages use the same "
            "sectioned layout.",
        ],
    },
    {
        "version": "2026.09.22.183",
        "headline": "Discovery: four categories",
        "changed": [
            "<b>Discovery shows four categories</b> — Whales, Rich, Dormants, "
            "Freshies — instead of eight tiles. A wallet is listed under every "
            "group it belongs to: a dormant whale is under Whales and under "
            "Dormants, labelled \"dormant whale\" on its row. The Dormants and "
            "Freshies tables show each wallet's size; the Whales and Rich "
            "tables show whether it is also dormant or fresh.",
        ],
    },
    {
        "version": "2026.09.22.182",
        "headline": "Whales, rich, dormant and freshie tiers; records per window",
        "changed": [
            "<b>Top wallets use your categories</b>: whale $100K+, rich "
            "$20K–$100K (in the wallet, stablecoins or any holding), crossed "
            "with behaviour — whales, rich, dormant rich, dormant whales, "
            "dormants, freshies, freshie rich, freshie whales. Under $20K and "
            "neither dormant nor fresh is discarded. /scan's rich now starts "
            "at $20K too. Older runs show the new categories without a rescan.",
            "<b>Discovery shows a record per window</b> — 7D · 30D · 120D · 360D: "
            "average entry MC and exit MC on the token, realised (RPNL) and "
            "unrealised (UPNL) P&amp;L across the top wallets, win rate, and each "
            "wallet's wins/losses, RPNL, UPNL and history state.",
        ],
        "fixed": [
            "A card Telegram refused (like a /walletcheck without its bold and "
            "sections) is repaired and resent formatted instead of as plain "
            "text; a refused reply is no longer lost.",
        ],
    },
    {
        "version": "2026.09.22.181",
        "headline": "Telegram cards you can read at a glance",
        "changed": [
            "<b>/scan wallet pages are sectioned</b> — 📍 on this token, 📊 last "
            "30 days, 💰 wallet, then the verdict — one fact per line with the "
            "value in bold, so you find numbers without reading sentences.",
            "The <b>/scan summary</b>, <b>/walletcheck</b> and <b>/dormantlist</b> "
            "follow the same pattern: values bold, missing values said "
            "briefly, the size of each dormant buy on its first line.",
        ],
    },
    {
        "version": "2026.09.22.180",
        "headline": "The wallet page is back to the layout you chose",
        "changed": [
            "<b>The wallet page is back as it was before .177</b> — the same "
            "cards, panels, tables and header. Only the data in them is more "
            "precise: named tokens, what the holder scan saw it holding when no "
            "buy was recorded, the scan's category, entry MC and holding age "
            "from the scan, the costed share on unrealised, ages in words.",
        ],
    },
    {
        "version": "2026.09.22.179",
        "headline": "Wallet page cards are back, shorter",
        "changed": [
            "<b>The wallet page is cards again</b> — found because, most "
            "recently seen, money, P&amp;L and holdings — each figure with its "
            "context line, in a smaller size. A figure RayTrack cannot know is "
            "left out instead of drawn as a dash; notes are one line.",
            "<b>Transfers under $10 are not listed</b> (dust and spam "
            "airdrops) — counted, and still in the totals.",
        ],
    },
    {
        "version": "2026.09.22.178",
        "headline": "Wallet pages fill in what the holder scan read",
        "fixed": [
            "<b>A wallet found by a holder scan shows what the scan read</b>: "
            "what it held, the market cap at its first buy, how long it has "
            "held, and why it qualified (whale, dormant, freshie) — on its "
            "sightings and its holdings. They said \"not read\".",
            "<b>Tokens are named</b>: any token a page shows as a bare address "
            "is named in the background within minutes, and every page picks "
            "the name up.",
            "Holdings say \"cost unknown\" once instead of in every column; an "
            "unrealised figure over part of a bag says what share it covers; "
            "price ages read \"8m\", not \"509s\".",
        ],
    },
    {
        "version": "2026.09.22.177",
        "headline": "A one-screen wallet page; Discovery categories up front",
        "changed": [
            "<b>The wallet page fits on a screen</b>: why this wallet is one "
            "row (token, CA, why, entry MC, position now); money and P&amp;L are "
            "compact strips; holdings are a table; empty columns are gone; the "
            "header is three buttons and a menu.",
            "<b>Discovery shows its categories first</b> — 🐋 Whales, 💤 "
            "Dormants, 🟢 Freshies — as tiles with counts. A tile shows that "
            "category's own evidence without scanning again.",
            "An open dashboard tab now offers a reload when a new release is "
            "live, instead of quietly running the old one.",
        ],
        "fixed": [
            "A scanned wallet's Entry MC was the token's cap at the time of "
            "the scan, not what the wallet bought at.",
        ],
    },
    {
        "version": "2026.09.22.176",
        "headline": "Wallets tracked in a group stay in the group",
        "changed": [
            "<b>In a group, /add, /remove and /trackedwallets answer in the "
            "group</b>, the list is edited right there, and alerts for a wallet "
            "tracked in a group post in that group — not in DMs.",
            "Each list is still one person's: only its owner can change it. "
            "Tapping someone else's list opens your own.",
            "Wallet buttons are one per row, so names are not cut off.",
        ],
    },
    {
        "version": "2026.09.22.175",
        "headline": "Telegram scans reach Scan History; alerts lead with the buy",
        "fixed": [
            "<b>Telegram scans are recorded again.</b> Since .165 every /scan "
            "failed to save after its card, so Scan History and Discovery "
            "never saw them, and the what-changed diff was lost.",
            "<b>/bundle and /cluster work on their own</b> — no /scan first. "
            "A scan from the last hour is reused; otherwise they read the "
            "holders themselves.",
            "A private page that could not be sent to your DM no longer "
            "says it was sent.",
        ],
        "changed": [
            "<b>Alerts lead with the event</b>: buyer type, token, amount and "
            "entry MC on the first two lines; addresses after; no repeated "
            "numbers; an unprofiled wallet is one line.",
            "<b>Tracking updates</b> start with a summary, and each event says "
            "when, who, how much, at what MC, the position before and after, "
            "and why. One trade seen twice is shown once.",
            "<b>Dashboard</b>: Discovery tabs (All · Whales · Dormants · "
            "Freshies) with each category's own evidence; Scan History #1 "
            "first; Top Wallets summary with Open + ⋯; a dormant wallet's "
            "re-entry and its return up top; Performance shows its method "
            "and the real signals behind each number.",
        ],
    },
    {
        "version": "2026.09.22.174",
        "headline": "Watches keep a current market reading; cleaner numbers",
        "fixed": [
            "<b>Every running watch is re-read every five minutes</b>, so the "
            "Watchboard and the token page show the cap, price and liquidity "
            "now — not what they were when the watch started, or nothing.",
            "<b>Change since watch</b> is shown whenever both caps are known.",
        ],
        "changed": [
            "<b>Numbers read like a trading screen</b>: $386.9K, $2.07M; "
            "prices to four figures ($0.0003912, $0.0₄3816); countdowns past "
            "a day in days (5d 21h 05m); a short \"no reading\" instead of a "
            "clipped badge.",
        ],
    },
    {
        "version": "2026.09.22.173",
        "headline": "Entry and exit market cap on every priced trade",
        "fixed": [
            "<b>Wins and losses show Entry MC and Exit MC</b> for tokens "
            "RayTrack never sampled: each trade's price times the token's "
            "supply, read from the same Helius call that names the token. "
            "Marked ~ as worked out, not a recorded reading.",
            "<b>Holdings show MC now</b> the same way where no market reading "
            "is stored. Tokens already in wallet histories get their supply on "
            "the next restart.",
        ],
    },
    {
        "version": "2026.09.22.172",
        "headline": "Top wallets on the Wallets page; a one-screen wallet summary",
        "added": [
            "<b>The Wallets page opens on every top wallet Discovery found</b> "
            "— why it qualified, where it was found, worth, holding, trades and "
            "whether its history has been read. The full inventory is one tab "
            "over.",
            "<b>Rescan</b> on every previously scanned contract, for the "
            "latest holder picture.",
        ],
        "changed": [
            "<b>The wallet page is a summary</b>: the sighting figures are one "
            "line each, and signal evidence, inflows, behaviour, network, "
            "alerts, lifecycle and coverage sit behind one row of tabs.",
        ],
        "removed": ["Trade replay, from the wallet page entirely."],
    },
    {
        "version": "2026.09.22.171",
        "headline": "A cleaner wallet page",
        "changed": [
            "<b>Found because and Most recently seen are separate</b>, and "
            "their amount, capital, entry price and entry MC are filled from "
            "the wallet's own buy of that token, with what it holds now.",
            "<b>The financial snapshot shows four figures</b> — portfolio, "
            "total, realised, unrealised — and the rest on one line.",
            "<b>P&amp;L is one summary</b> for the period you pick, with a "
            "Custom button for any date range. The eight-row table is gone.",
            "<b>Top 5 holdings has a Refresh button</b> for current price and "
            "market cap; entry MC stays as it was at the buy.",
            "<b>Wins and losses take a custom query</b>: since when, a minimum "
            "size, and how many.",
        ],
        "removed": [
            "The full open and closed position tables, token performance and "
            "the trade activity feed from the wallet page.",
        ],
    },
    {
        "version": "2026.09.22.170",
        "headline": "Previously scanned contracts are back on Discovery",
        "added": [
            "<b>Discovery lists every contract scanned before</b> — from "
            "Telegram or the dashboard — once each, newest first, with when, "
            "who, how many scans and its top-wallet count. Open shows the "
            "stored result without scanning again.",
        ],
    },
    {
        "version": "2026.09.22.169",
        "headline": "Discovery reads its top wallets' trade history",
        "fixed": [
            "<b>A top wallet opened from Discovery showed NOT MEASURED "
            "everywhere</b> — RayTrack had never read its trades. Each dashboard "
            "Discovery run now queues a bounded history read for its top "
            "wallets, largest first, so their P&amp;L, 30D and 60D fill in.",
            "<b>The wallet page says when its history is being read</b> and "
            "re-checks every 10 seconds until the figures land, instead of "
            "sitting at NOT MEASURED with no explanation.",
        ],
    },
    {
        "version": "2026.09.22.168",
        "headline": "Discovery: readable reasons, no runs table",
        "fixed": [
            "<b>Discovery's \"why it surfaced\" column printed "
            "\"[object Object]\"</b>. It shows the reason in words now, for "
            "older runs too.",
        ],
        "removed": [
            "<b>The Discovery runs table.</b> Past runs — Telegram and "
            "dashboard — are in Scan History, which opens them.",
        ],
    },
    {
        "version": "2026.09.22.167",
        "headline": "Discovery keeps top wallets only",
        "changed": [
            "<b>Discovery now keeps only top wallets from a contract's top 50 "
            "holders</b>: freshies, dormant wallets and whales always; anyone "
            "else only with $100K+ in their wallet, in the token or in "
            "stablecoins. Everything under that is discarded and never "
            "enriched.",
            "<b>Runs recorded before this</b> are shown through the same rule, "
            "with a count of rows that could not prove they qualify and a "
            "button to re-run the contract.",
        ],
    },
    {
        "version": "2026.09.22.166",
        "headline": "A lighter, faster dashboard",
        "changed": [
            "<b>Wallet rows have Open plus a ••• menu</b> instead of nine "
            "buttons; the Wallets page is labelled as the inventory it is and "
            "opens most-recent first.",
            "<b>Top Wallets switches period instantly</b> — each wallet is "
            "worked out once for all six periods.",
            "<b>A page you leave stops loading</b>, instead of finishing reads "
            "nobody will see.",
        ],
        "added": [
            "<b>Health shows how many database queries and how much data each "
            "dashboard route uses</b>, beside its speed.",
        ],
    },
    {
        "version": "2026.09.22.165",
        "headline": "One scan history for Telegram and the dashboard; Discovery enriches only notable holders",
        "added": [
            "<b>Every /scan in Telegram now lands in the dashboard's Scan "
            "History and Discovery</b>, marked Telegram, with who ran it and in "
            "which chat — beside dashboard runs, in one list. Failed scans are "
            "kept too.",
        ],
        "changed": [
            "<b>Discovery reads the top 50 holders and enriches only the "
            "notable ones</b> — whales, freshies, dormant wallets, early buyers "
            "and cluster members. Holders read, notable, enriched, needs "
            "evidence and excluded are counted separately.",
            "<b>Market data says what it is</b>: LIVE only when current and "
            "complete, otherwise PARTIAL, STALE (with its age) or NO DATA — "
            "and a watch's own status is shown apart from its market data.",
        ],
        "fixed": [
            "<b>The dashboard's Scans page was empty</b> while scans ran every "
            "day: it read a table nothing wrote.",
        ],
    },
    {
        "version": "2026.09.22.164",
        "headline": "/scan leads with what changed since your last scan",
        "changed": [
            "<b>/scan's \"since your last scan\"</b> now starts with the counts "
            "— new, gone, added, reduced — and a first scan says it set the "
            "baseline instead of showing an empty section.",
        ],
    },
    {
        "version": "2026.09.22.163",
        "headline": "Postmortems for poor signals, and follower patterns",
        "added": [
            "<b>Postmortem</b> on the dashboard's alert page when an alert did "
            "badly: liquidity collapsed, the alerted wallet sold, no follow-"
            "through, or too little data — only what the record shows, never "
            "a guessed cause.",
            "<b>Leader / follower</b> on the wallet page: wallets that "
            "repeatedly bought the same tokens shortly after (or before) this "
            "one, on 3+ tokens. Shown as an observed pattern — not a claim "
            "that anyone is copying or controlling anyone.",
        ],
    },
    {
        "version": "2026.09.22.162",
        "headline": "Consensus and early buyers on every token page",
        "added": [
            "<b>Smart-money consensus</b> on the dashboard's token page: which "
            "recorded wallets are buying, selling or both over 7 days, the "
            "capital each way, and how concentrated the buying was.",
            "<b>Early-buyer cohorts</b>: buyers grouped by how soon after "
            "launch they came in (0–5m, 5–15m, …), how each group has done, and "
            "wallets that were early on other tokens too.",
        ],
    },
    {
        "version": "2026.09.22.161",
        "headline": "Wallet DNA and behaviour changes on every wallet page",
        "added": [
            "<b>Wallet DNA</b> on the dashboard's wallet page: how often it "
            "builds positions in several buys, sells in parts, re-enters, how "
            "concentrated it is, its chains, recent activity and funding — "
            "each with its sample, and no score.",
            "<b>Behaviour change</b>: an unusually large buy, a burst of "
            "trading, a return after a long gap or a new chain, each shown "
            "against the wallet's own history — never a guess at intent.",
        ],
    },
    {
        "version": "2026.09.22.160",
        "headline": "Wallet histories stuck at \"partial\" start filling in",
        "fixed": [
            "<b>Wallet histories read part-way before the last update</b> now "
            "resume too — the earlier fix only reached new ones.",
            "<b>Solscan shows its real state</b> from the first minute after a "
            "restart, not only after something happened to call it.",
        ],
    },
    {
        "version": "2026.09.22.159",
        "headline": "No stale tracking updates, and no silent failures",
        "fixed": [
            "<b>Stopping or changing tracking while a check is running</b> no "
            "longer lets that check send its update.",
            "<b>A command that fails now says so</b> in one short line, "
            "instead of silence — and never shows the error itself.",
        ],
    },
    {
        "version": "2026.09.22.158",
        "headline": "Alerts lead with what happened; Discovery looks past the biggest bags",
        "changed": [
            "<b>Buy alerts lead with the facts</b> — who bought what, how much, "
            "at what market cap — then <b>why RayTrack alerted</b>. The signal "
            "score moved below them as a summary.",
            "<b>A wallet with no profile is no longer shown as \"weak\".</b> "
            "The score now says it only rates the buy against the token.",
            "<b>Discovery profiles freshies, dormant wallets, early buyers and "
            "cluster members first</b>, not just the largest holders, drops "
            "dust with no signal, and shows how many holders it did not "
            "examine closely.",
        ],
    },
    {
        "version": "2026.09.22.157",
        "headline": "Best, Good and Bad dormant wallets",
        "added": [
            "<b>Best, Good and Bad dormant wallets</b> on the dashboard's "
            "Dormant page, from what happened after each re-entry. Nothing is "
            "classified on fewer than three graded re-entries.",
        ],
    },
    {
        "version": "2026.09.21.156",
        "headline": "Top Wallets on the dashboard, and a simpler /settings",
        "added": [
            "<b>Top Wallets</b> on the dashboard: what wallets made or lost over "
            "30D, 60D, 90D, 180D, 1Y or all time, from RayTrack's own ledger, "
            "sorted across every matching wallet. A wallet seen for less than "
            "the period is left out rather than ranked on part of it.",
            "<b>New /flag kinds</b>: arb, mev, sniper, deployer, funding, "
            "bridge, lp and airdrop. A sniper is no longer filed as a bot.",
        ],
        "changed": [
            "<b>The dashboard sidebar is regrouped</b>: Monitoring, "
            "Intelligence, Wallets, Deployments, then System.",
            "<b>/settings shows values first</b>; the explanations are behind "
            "Advanced.",
            "<b>/dormantlist says \"0 wallets\"</b> instead of a dash, busiest "
            "token first.",
        ],
        "fixed": [
            "<b>/settings showed the defaults in every chat</b> instead of the "
            "chat's own values.",
        ],
    },
    {
        "version": "2026.09.21.155",
        "headline": "Coordination on every scan, and wallet history that keeps filling in",
        "added": [
            "<b>/scan now has a COORDINATION section</b>: bundle-like groups "
            "(same slot plus a shared funder), coordinated same-slot entries, "
            "and funding clusters — marked experimental. Nothing is called a "
            "verified bundle without proof, and known exchanges never form a "
            "cluster.",
            "<b>/bundle &lt;ca&gt;</b> and <b>/cluster &lt;ca&gt;</b> open the "
            "detail from the latest scan: wallets, slot, combined capital, "
            "and the evidence.",
        ],
        "fixed": [
            "<b>Wallet history no longer stops at \"partial\".</b> A wallet "
            "read part-way now continues on its own until its history starts, "
            "the provider has no more, or a page ceiling is reached — and the "
            "page says which.",
            "<b>Solscan shows as unsupported</b> instead of \"ok\" — the key "
            "works but its plan answers none of the calls RayTrack makes.",
        ],
    },
    {
        "version": "2026.09.21.154",
        "headline": "Tracked wallets are now yours alone, and old updates stop replaying",
        "fixed": [
            "<b>Your tracked wallets are private to you.</b> Everyone starts "
            "with an empty list. In a group, each person has their own list — "
            "nobody else can see it, count it, or get its alerts — and alerts "
            "for it arrive in your DM.",
            "<b>The old default list of 89 wallets is no longer tracked for "
            "anybody.</b> What RayTrack recorded about them is kept.",
            "<b>/add &lt;wallet&gt; &lt;name&gt;</b> saves a named wallet. It "
            "gets no tier, and nothing is sent until you switch its alerts "
            "on. Switching alerts on never replays what the wallet did "
            "before.",
            "<b>Re-enabling tracking on a token no longer replays old "
            "updates.</b> It used to send everything since the last time it "
            "was on, and measured moves from the old starting price.",
        ],
    },
    {
        "version": "2026.09.18.153",
        "headline": "The dashboard sign-in checks the token before letting you in",
        "fixed": [
            "<b>A wrong or out-of-date admin token no longer opens a dashboard "
            "full of errors.</b> The token is checked with the server first; a "
            "wrong one stays on the sign-in screen with \"Invalid admin token\".",
            "<b>If the token stops working mid-session</b> — changed in the "
            "server settings, for example — the dashboard returns to the "
            "sign-in screen once, saying the session expired, instead of "
            "showing \"unauthorised\" in every panel.",
            "<b>A newly changed admin token works straight away.</b> The "
            "server used to keep accepting the old one until it restarted.",
        ],
    },
    {
        "version": "2026.09.18.152",
        "headline": "/walletcheck and the wallet page now tell the same story",
        "fixed": [
            "<b>A wallet no longer reads as empty on the wallet page while "
            "/walletcheck shows it holding thousands.</b> The page built its "
            "holdings only from trades RayTrack had recorded, so a wallet it "
            "had never followed showed nothing. Holdings now come from what "
            "the wallet actually holds, with the cost filled in wherever a "
            "buy was recorded.",
            "<b>Unknown cost is shown as unknown, not $0.</b>",
            "<b>Unrealised profit is no longer inflated</b> for positions "
            "bought partly in trades nobody could price. It is counted only "
            "on the part whose cost is known.",
            "<b>/walletcheck on Base, Ethereum, BNB and Robinhood</b> now "
            "shows the RayTrack section and reads the wallet's history, as it "
            "already did on Solana.",
        ],
        "added": [
            "<b>/walletcheck reads the wallet's history before it answers</b> "
            "— a few seconds of it, with the rest read shortly after — so the "
            "first card already shows trades and PnL where they exist.",
            "<b>Every card and page says why its numbers differ</b>: holdings "
            "with no recorded buy, quantities that don't match the trades, "
            "and GMGN's own 30-day figure shown as GMGN's, next to RayTrack's.",
        ],
    },
    {
        "version": "2026.09.18.151",
        "headline": "Any wallet you check now gets its trading history read",
        "added": [
            "<b>/walletcheck reads the wallet's past.</b> Checking a wallet "
            "now queues a bounded read of its history, on all five chains. "
            "Run it again a minute later and the card shows its trades, "
            "realised profit, 30-day and 60-day results, top holdings, first "
            "funding and any dormancy — for wallets the bot never tracked, "
            "not only the ones it did.",
            "<b>Profit is priced at the time of the trade.</b> A Solana buy "
            "from March is valued at March's SOL price, not today's. When no "
            "price near that hour exists, the trade keeps its quantity and "
            "its cost is shown as unknown, never as zero.",
            "<b>Holdings are checked against what the wallet actually has.</b> "
            "A position the wallet has since sold or sent away is no longer "
            "counted as unrealised profit.",
            "<b>A Backfill history button on the wallet page</b> does the "
            "same from the dashboard.",
        ],
        "fixed": [
            "<b>The wallet page's period table no longer fails</b> for a "
            "wallet whose history starts mid-position, where some sales had "
            "a known cost and some did not.",
            "<b>Dormancy is not claimed for a short pause.</b> A wallet that "
            "trades every few hours and then stops for four days is not "
            "called dormant; the same 7-day floor the alerts use applies.",
        ],
        "known": [
            "Only a limited amount of history is read per check, and for at "
            "most a year. A very busy wallet can show 'more history exists', "
            "and a period longer than what was read is shown as "
            "insufficient rather than guessed.",
            "Base and BNB history comes from a provider with a small daily "
            "allowance, so on a busy day a check can say it is rate-limited "
            "and try again later.",
        ],
    },
    {
        "version": "2026.09.18.150",
        "headline": "A wallet page that shows the trades, not just the scores",
        "fixed": [
            "<b>A buy paid for in USDC is no longer recorded at the network "
            "fee.</b> For wallets the bot tracks, a purchase paid in a "
            "stablecoin — or in wrapped SOL the wallet already held — moved "
            "no SOL, so it was stored at about a cent. Everything built on "
            "that cost was wrong afterwards: a $14,000 position looked like a "
            "twenty-thousand-fold win the moment any of it was sold.",
            "<b>Alert outcomes are counted again.</b> The bot measured what "
            "happened after each alert, stored it, and then looked for it "
            "under a name it never used — so every win rate, median return "
            "and outcome in the dashboard read as 'not measured yet'.",
            "<b>Selling half a position no longer moves your entry price.</b> "
            "When a sale could not be priced, its share of the cost stayed in "
            "the position, which quietly raised the average entry and shrank "
            "every profit reported after it.",
        ],
        "added": [
            "<b>The wallet page is now an investigation.</b> It opens with why "
            "RayTrack found the wallet — the signal, the token, the size, the "
            "market cap it bought at and the transaction — then what it holds, "
            "what it realised, its best and worst results, every trade with "
            "the position around it, and a replay of how it traded any one "
            "token.",
            "<b>30-day and 60-day PnL, side by side.</b> A period longer than "
            "RayTrack has been watching the wallet is refused and says how "
            "many days it actually covers, rather than answering with a "
            "shorter one.",
            "<b>Airdrops, claims and transfers in are kept out of trading "
            "PnL.</b> Free value is listed on its own, and money made selling "
            "a bag whose cost was never known is reported as proceeds rather "
            "than as profit.",
            "<b>Transfers and funding are recorded for tracked wallets.</b> "
            "Where a wallet's money came from, and what arrived for free, can "
            "now be answered for the wallets the bot follows.",
        ],
        "known": [
            "<b>For a wallet the bot does not track, RayTrack still sees only "
            "the buys it alerted on.</b> Its sells are invisible, so the page "
            "says 'buys only' and never presents a position as proof the "
            "wallet still holds it.",
            "<b>Nothing on the page is read live.</b> Prices and market caps "
            "are the last readings the bot stored, each shown with its age.",
        ],
    },
    {
        "version": "2026.09.17.149",
        "headline": "Launchpad launches are checked first, and /watchlist asks less",
        "fixed": [
            "<b>New launchpad launches are checked sooner.</b> More than half "
            "of them were going stale before anyone looked. A launch on a "
            "supported launchpad now moves ahead of a large pool nobody "
            "recognises. A known wealthy or long-quiet deployer still comes "
            "first.",
            "<b>/deployerstatus shows how many launches were attributed.</b> "
            "On the Launchpads tab, each platform now says how many of its "
            "launches were proven to be from that platform.",
            "<b>/watchlist makes fewer outside requests.</b> A token the bot "
            "priced in the last ten minutes is shown from that reading, with "
            "its age, before any price service is asked.",
        ],
        "notes": [
            "<b>No change to alert thresholds or to what triggers an "
            "alert.</b> The admin dashboard was also redesigned, which does "
            "not change anything in Telegram.",
        ],
    },
    {
        "version": "2026.09.17.148",
        "headline": "Housekeeping: unused code removed",
        "fixed": [
            "<b>An unused permission check is gone.</b> It would have treated "
            "everyone as an owner if the owner list were ever empty. Nothing "
            "used it, so nothing changes today, but it can no longer be "
            "picked up by mistake.",
        ],
        "notes": [
            "<b>No change to commands, alerts or thresholds.</b>",
        ],
    },
    {
        "version": "2026.09.17.147",
        "headline": "/walletcheck shows what RayTrack already knows",
        "fixed": [
            "<b>/walletcheck now says whether RayTrack knows the wallet.</b> "
            "Under the live read, a short section gives its stage (observed, "
            "candidate, approved, watcher), whether the bot tracks it, how "
            "many alerted tokens it has been seen in, and when it was last "
            "seen. It costs no extra calls, and a wallet the bot has never "
            "met says so.",
            "<b>New launches on a known launchpad are checked sooner.</b> "
            "A launch on a supported launchpad, or a token the chain proved "
            "was just created, now moves ahead of unattributed pools in the "
            "queue. A known wealthy deployer still comes first.",
        ],
        "notes": [
            "<b>No change to alert thresholds or to what triggers an "
            "alert.</b> The rest is behind the scenes: the dashboard's "
            "deployment export now matches the filters on screen, and the "
            "public health page no longer shows group chat IDs.",
        ],
    },
    {
        "version": "2026.09.16.146",
        "headline": "Robinhood launch detection catches up again",
        "fixed": [
            "<b>Robinhood launches were being found late again.</b> Its "
            "network started refusing busy stretches with a message the scan "
            "did not recognise as \"ask for less\", so it stopped at the refusal "
            "every time and fell about an hour and a half behind. It now "
            "narrows the range and carries on, as it already did for Base.",
        ],
        "notes": [
            "<b>No change to alert thresholds.</b> The dashboard's queue view "
            "also now counts launches lost to staleness correctly — it had "
            "been reporting them as checked.",
        ],
    },
    {
        "version": "2026.09.16.145",
        "headline": "Buttons respect a locked room, and the dashboard gets deeper",
        "fixed": [
            "<b>Buttons in a locked room now do nothing.</b> A keyboard sent "
            "while a room had access kept working after access was taken "
            "back, or during lockdown — including buttons that start "
            "tracking. A press now only counts where a typed command would.",
            "<b>The deployment card says FDV, not MC.</b> The launch feed "
            "reports fully diluted value, which for a new token can sit well "
            "above its market cap. It was labelled as a market cap.",
            "<b>/deployerstatus says which chain is behind.</b> The Chains "
            "page now shows each chain's enrichment rate, how many launches "
            "wait there and for how long, and the status card counts any "
            "deployment card Telegram refused.",
        ],
        "notes": [
            "<b>No change to alert thresholds, tracking or any command's "
            "results.</b> The rest is the admin dashboard: deployment and "
            "launchpad pages that show where a launch stopped, quick views, "
            "chain tabs and filters on every major list, and a watched "
            "token's page no longer loses its market caps.",
        ],
    },
    {
        "version": "2026.09.16.144",
        "headline": "Table headings now sort the whole list, not just the page "
                    "you can see",
        "fixed": [
            "<b>Clicking a column heading sorts every matching row.</b> It "
            "used to reorder only the rows already on screen, while a "
            "separate dropdown ordered the real list — so on a list of 300 "
            "wallets shown 100 at a time, «top by worth» was the top of "
            "whichever hundred had been loaded. Headings and the dropdown are "
            "now the same control, clicking twice reverses the order, and the "
            "table says underneath which of the two it did.",
            "<b>A column the database cannot sort no longer pretends it "
            "can.</b> Those headings still order what is on screen and say so, "
            "instead of looking identical to the ones that order everything.",
            "<b>The token page shows every market cap it holds, each saying "
            "which one it is.</b> One tile read «Market cap —» while the alert "
            "timeline three panels below listed an entry cap of $1.84m on the "
            "same screen — the tile read a snapshot series that stays empty "
            "until an alert horizon is measured, so a token the bot had priced "
            "twice looked like one nobody could price. Now: at watch, at first "
            "alert, at last alert, peak sampled, at detection — each with its "
            "liquidity and when it was taken. A moment that never happened is "
            "left out rather than dashed, because a dash reads as a lookup "
            "that failed.",
            "<b>«Holders» now says why it is empty</b> instead of showing a "
            "bare dash — and no longer claims Solana cannot read holders, "
            "which it can.",
            "<b>The API no longer publishes its own map.</b> The interactive "
            "documentation pages listed every admin route and its parameters "
            "to anyone who could reach the server, without asking for a "
            "token. Nothing secret was in them — the value to an attacker is "
            "the map. They are off unless deliberately switched on.",
            "<b>Telegram no longer reads as 14% broken.</b> Tapping a button "
            "twice answers «message is not modified» — nothing failed, the "
            "message already says what the edit would have made it say — and "
            "that was being counted as a failed send. API usage showed 45 "
            "failures in 321 calls, almost all of them taps.",
            "<b>A panel that fails offers «Retry»</b> and puts the raw error "
            "behind «Technical details», instead of printing it into the "
            "sentence. A panel that is loading shows a placeholder the shape "
            "of what is coming, so arriving data no longer jumps the page.",
        ],
        "added": [
            "<b>Saved views, pinned tokens and wallets, and a recently-viewed "
            "list.</b> Set the filters you want and name them; they reopen "
            "exactly as saved, and the link still works if you send it to "
            "someone. Pinned and recent sit on the Command Centre.",
            "<b>A COLUMNS control on every dense table</b> — wallets, "
            "rankings, dormant sightings and a token's wallet panel.",
            "<b>The alpha feed can be sorted, paused and marked as read</b>, "
            "with unread rows marked so you can see what arrived since you "
            "last looked.",
            "<b>Rankings can be downloaded</b> as text, CSV or JSON — with "
            "the sample floor written into the file, because a league table "
            "without it is a list of names.",
            "<b>Health shows each part of the system as its own card</b>, "
            "including one per chain. BNB and Robinhood read as «partial» "
            "rather than broken: they are not faulty, they are limited.",
            "<b>Search results are grouped</b> by tokens, wallets, alerts and "
            "the rest.",
            "<b>A COLUMNS control on the wallet table.</b> Hide the columns "
            "you do not use; the choice is remembered in your browser. "
            "Compact/Normal/Dense still set the starting point, and Reset "
            "hands it back to them.",
            "<b>The sort now travels in the link.</b> Copying the address bar "
            "reproduces the same ordering for whoever you send it to.",
        ],
    },
    {
        "version": "2026.09.16.142",
        "headline": "Robinhood launches are being traced again",
        "notes": [
            "<b>No code change in this release</b> — this is the measurement "
            "of the last one. Over the past day, Robinhood launches traced "
            "back to a deployer went from 7% to <b>68%</b>, and the scan that "
            "watches the chain now sits about twenty seconds behind it "
            "instead of four and a half days.",
            "<b>What is still behind:</b> the enrichment queue. Launches "
            "arrive at about 74 a minute and about 29 a minute get the full "
            "check, so roughly a third of a day's launches go stale before "
            "they are assessed. Alert thresholds are unchanged.",
        ],
    },
    {
        "version": "2026.09.16.141",
        "headline": "The admin dashboard fits a phone",
        "fixed": [
            "<b>Three pages ran off the side of a phone screen.</b> API usage, "
            "Discovery and any page with a wallet timeline pushed the whole "
            "page sideways instead of letting the wide table scroll on its "
            "own. Every page now fits a 375px screen, and wide tables scroll "
            "where they sit.",
            "<b>The address box on Discovery was half off the screen</b> on a "
            "phone. It now drops onto its own line under the chain picker.",
            "<b>Escape closes the menu</b> on a phone, like every other panel "
            "in the dashboard.",
        ],
        "notes": [
            "<b>No change to alerts, tracking or any command.</b> This is the "
            "admin dashboard only.",
        ],
    },
    {
        "version": "2026.09.16.140",
        "headline": "Lighter database load behind the dashboard and the launch queue",
        "notes": [
            "<b>No change to alerts.</b> The admin dashboard's busiest pages "
            "and the launch queue now ask the database far less: one summary "
            "that took about 1.7 seconds on every refresh takes well under "
            "one, and totals that only change slowly are no longer recounted "
            "every minute.",
        ],
    },
    {
        "version": "2026.09.16.139",
        "headline": "Base and Robinhood launch detection catch up to the present",
        "fixed": [
            "<b>Robinhood launches were being found days late.</b> The scan "
            "that watches Robinhood for new tokens read a few seconds of the "
            "chain each minute, so it had fallen four and a half days behind "
            "— every Robinhood launch it reported was already old, which is "
            "why so few of them could be traced to a deployer. It now reads "
            "fast enough to keep up, and jumps straight to the last two hours "
            "when it falls far behind.",
            "<b>Base launch detection was stuck.</b> A single airdrop that "
            "minted to five thousand wallets in three blocks was too large "
            "for the node to return, and the scan kept asking for it. It now "
            "narrows down to one block at a time and steps past anything the "
            "node still refuses.",
        ],
    },
    {
        "version": "2026.09.15.138",
        "headline": "Tracked wallets' sells are recorded, so their results can be measured",
        "fixed": [
            "<b>A tracked wallet's sells were never recorded.</b> The bot saw "
            "every buy and sell they made but kept only the buys it alerted "
            "on, so no position ever closed and profit, win rate and exits "
            "could not be worked out for the wallets it follows most closely. "
            "Both sides are recorded now, and those numbers fill in as the "
            "wallets trade.",
        ],
        "notes": [
            "<b>No change to alerts.</b> Behind the scenes: keys and tokens "
            "can no longer appear in the bot's logs, and Telegram delivery "
            "speed and failures are now measured on the admin dashboard.",
        ],
    },
    {
        "version": "2026.09.15.137",
        "headline": "Launch cards name the launchpad; Base launch detection keeps up",
        "fixed": [
            "<b>Deployment alerts now say which launchpad a token came from</b> "
            "— but only when the chain itself proves it, or a data provider "
            "that read the chain says so. A token merely trading on a "
            "platform's pool is not labelled as launched there.",
            "<b>Base launch detection could stall.</b> When the Base node "
            "said a block range was too large, the bot asked for the same "
            "range again every minute and never moved on. It now asks for a "
            "smaller range and keeps going.",
        ],
        "notes": [
            "<b>Admin dashboard:</b> wallet discovery now shows each holder's "
            "position, wallet worth, profit on the token and trading record, "
            "which the scan was reading and then discarding; tokens are shown "
            "by their ticker everywhere, with the full contract beside it; "
            "wallet alerts show their signal score and lead wallet again.",
        ],
    },
    {
        "version": "2026.09.15.136",
        "headline": "Robinhood and BNB launches get their deployer",
        "fixed": [
            "<b>Robinhood launches were almost never named.</b> About 780 a "
            "day ended as «history too deep» because the bot had Robinhood's "
            "block time wrong by twenty times and so looked back three minutes "
            "when it thought it was looking back an hour. It now checks each "
            "new Robinhood token against the chain itself the moment it "
            "appears — which also sorts real launches from old tokens minting "
            "again — and can find a launch's creation up to two days back.",
            "<b>BNB</b> had its block time wrong too (0.45 seconds, not 3), so "
            "the queue thought BNB launches had over an hour to be looked up "
            "when they had minutes. They are now ranked with the time they "
            "really have, and searched as far back as the free node allows.",
        ],
        "notes": [
            "<b>Admin dashboard:</b> the watchboard shows price, 5m / 1h / 24h "
            "moves and LIVE or STALE on every card; Tokens shows market cap, "
            "liquidity and volume; a token's page shows its launch, deployer, "
            "tradeability and risk; Deployment Intel shows whether the queue "
            "is keeping up and why launches fail per chain.",
        ],
    },
    {
        "version": "2026.09.15.135",
        "headline": "Measuring why launches still end without a deployer",
        "notes": [
            "<b>No change to alerts.</b> Since the last update about one "
            "launch lookup in forty was refused by a rate limit, against one "
            "in four across everything before it, and Helius has stopped "
            "refusing the bot on the new key.",
            "<b>What is left:</b> the most common reason a launch still has no "
            "named deployer is now that its history is too long to page back "
            "to the creation. This update records which chain and launchpad "
            "that happens on, so the next fix goes to the right place.",
        ],
    },
    {
        "version": "2026.09.13.134",
        "headline": "Solana launches get their deployer from Helius, and a rebuilt admin dashboard",
        "fixed": [
            "<b>Fewer Solana launches stuck at «wallet not identified».</b> "
            "The public Solana node refuses a large share of lookups from our "
            "server. Deployer lookups now go to Helius first, within a fixed "
            "hourly allowance so wallet alerts on the same key are never "
            "crowded out, and fall back to the public node when Helius is "
            "busy or the allowance is spent.",
        ],
        "notes": [
            "<b>Admin dashboard:</b> one navigation with Back that returns to "
            "the exact list and filters you came from, Ctrl+K search that "
            "finds tokens, deployments, deployer wallets and scans, a "
            "Launchpads table with clear LIVE / PARTIAL / NOT DETECTED "
            "status, API usage by feature and chain, and a System health "
            "table. No change to Telegram alerts or commands.",
        ],
    },
    {
        "version": "2026.09.12.133",
        "headline": "A buy that wraps SOL is no longer reported at twice its size",
        "fixed": [
            "<b>Buy sizes are right again when the wallet wraps SOL to pay.</b> "
            "Yesterday's fix taught the bot to read payments made in wrapped "
            "SOL, USDC and other tokens — but a wallet that wraps SOL inside "
            "the same swap has that payment reported twice by the chain, once "
            "as the SOL leaving its balance and once as the wrapped SOL "
            "reaching the pool. Both were counted, so those alerts claimed "
            "<b>exactly twice</b> what was spent. Measured live: 4.1 SOL read "
            "as 8.2. Sizes now come from what the wallet actually ended up "
            "holding, which cannot be counted twice.",
        ],
    },
    {
        "version": "2026.09.12.132",
        "headline": "Where this week's launch fixes landed",
        "notes": [
            "<b>No change to the bot — this is the measurement.</b> Across "
            "the last three updates: launches detected per minute doubled as "
            "the pool feed recovered, the backlog kept shrinking anyway, "
            "lookups refused by our own rate limiter fell from about 1,600 "
            "an hour to none, and launches sent back for a retry fell by "
            "seven in eight.",
            "<b>Still the known gap:</b> most launches on Ethereum, Base and "
            "Robinhood still end as «wallet not identified». The fix for "
            "that only applies to launches seen since yesterday, so the "
            "older backlog keeps the old behaviour until it drains.",
        ],
    },
    {
        "version": "2026.09.12.131",
        "headline": "The launch queue keeps full speed when a source is busy",
        "fixed": [
            "<b>A minute's work is no longer lost when a data source is "
            "busy.</b> When a launch could not be looked up because our own "
            "rate limiter was holding that source back, the launch kept its "
            "place — but so did the slot it was holding, so the minute went "
            "half used and the backlog grew. The slot now goes to a launch "
            "on a source that is answering.",
        ],
    },
    {
        "version": "2026.09.12.131",
        "headline": "Buys paid for in anything but SOL are seen, and so are "
                    "fills that cross no pool",
        "fixed": [
            "<b>A buy paid for in USDC, in wrapped SOL, or by swapping "
            "another token is now measured properly.</b> Buy size was read "
            "from the SOL that left the wallet, so a purchase routed through "
            "an aggregator looked like whatever the fee cost. A reported "
            "$14,000 buy from a wallet holding $3.7m reached the size floor "
            "as <b>66 cents</b> and was dropped as dust. Tokens quoted "
            "against something other than SOL were affected on every single "
            "buy.",
            "<b>Buys that never touch a pool now arrive.</b> The bot listened "
            "to a token's pools, so a fill served straight from a market "
            "maker's own inventory — which is what that $14,000 buy was — was "
            "never delivered at all, and neither was anything trading on a "
            "pool created after the watch started. It listens to the token "
            "itself now, which every swap of it names.",
            "<b>A wallet looked at once and passed over is no longer silent "
            "for good.</b> If its holdings could not be priced at the time, "
            "nothing was ever established about it, and it stayed unreported "
            "on that token however much it bought afterwards. Reported as a "
            "whale adding to a position it had opened before the watch began.",
            "<b>A buy the bot cannot put a price on says so</b> rather than "
            "printing «$0», and is no longer mistaken for a small one.",
        ],
    },
    {
        "version": "2026.09.12.130",
        "headline": "A launch waiting on a busy source is retried in the same minute",
        "fixed": [
            "<b>Launches are enriched faster when a data source is busy.</b> "
            "Yesterday's fix stopped a launch being written off because our "
            "own rate limiter refused the lookup — but it handed the launch "
            "back to the queue immediately, so the minute's work went "
            "unused. It now waits out the rest of the same minute and is "
            "looked up as soon as the source reopens, which is usually "
            "seconds later.",
        ],
    },
    {
        "version": "2026.09.12.129",
        "headline": "Fewer lookups wasted on tokens that were not launching",
        "fixed": [
            "<b>A launch made through a launchpad now gets its deployer "
            "named.</b> The wallet behind it was being looked for in a "
            "window of recent blocks that had usually closed by the time the "
            "launch reached the front of the queue — so it came back as "
            "«wallet not identified» on nine of every ten launches. It now "
            "uses the transaction the scan already saw, which does not "
            "expire.",
            "<b>Ordinary minting is no longer mistaken for a launch.</b> A "
            "token whose supply appeared across several transactions cost a "
            "lookup to rule out, once for every such token. That is now read "
            "from what the scan already had, and the lookup is spent on real "
            "candidates instead.",
            "<b>A launch is no longer written off because a data source was "
            "busy.</b> When our own rate limiter refused a lookup, the "
            "launch still used up one of its three tries — so it could end "
            "as «wallet not identified» having never actually been looked "
            "up. Those attempts are now kept.",
        ],
    },
    {
        "version": "2026.09.12.128",
        "headline": "/dailyreport answers in the chat, not in your DMs",
        "fixed": [
            "<b>/dailyreport in a group replied “Sent to your direct "
            "messages” three times</b> and put the report in a DM. It now "
            "posts in the room it was asked in, which is where it is wanted "
            "and where the daily one goes anyway. Reading <i>another</i> "
            "chat's report still answers privately, and is still admin-only.",
            "The schedule is <b>one line under the report</b> rather than a "
            "card of its own, and only the first message quotes the command — "
            "answering one command with four messages made a group unreadable.",
        ],
        "added": [
            "<code>/dailyreport status</code> — the full schedule card on its "
            "own: when the next one is due, whether this period has gone out, "
            "and the last delivery error if there was one.",
        ],
    },
    {
        "version": "2026.09.12.127",
        "headline": "A 24-hour wallet report for the tokens a room tracks",
        "added": [
            "<b>A daily wallet intelligence report.</b> Once every 24 hours, "
            "for every token this room is <i>tracking</i>: how many freshies "
            "came in, how many dormant wallets woke up, which whales, smart "
            "money and KOLs added, what they put in, and a verdict per token "
            "with the reasoning under it. It pins itself, which is what "
            "notifies everybody in the group.",
            "<b>/dailyreport</b> — the same report on demand, for anybody in "
            "the room. It shows when the next one is due and what the current "
            "period says so far.",
            "Scope is <b>what the room tracks</b> and nothing else. A token "
            "that alerted but was never tracked is not in it, and neither is "
            "another room's.",
        ],
        "known": [
            "<b>The selling side is unread, and the report says so per "
            "token.</b> Nothing in RayTrack records a sell yet, so there is no "
            "distribution section and no exit count — and <i>“no exits”</i> is "
            "never printed, because nobody looked. The accumulation half is "
            "complete.",
            "Category totals in the summary are counted <b>once per token</b>, "
            "so a wallet active in two tracked tokens counts twice. The card "
            "says so rather than passing them off as unique wallets.",
            "Pinning needs the bot to be an <b>admin that can pin</b>. Without "
            "it the report still arrives, just without the notification.",
        ],
    },
    {
        "version": "2026.09.11.126",
        "headline": "The dormant list stops saying every sleeper sold out",
        "fixed": [
            "<b>Every row of a dormant list on Ethereum or Base read “sold "
            "out · P&amp;L +$0”</b>. None of them had. Positions are read by "
            "walking a Solana token account, which an <code>0x</code> wallet "
            "does not have, so the read failed for every wallet — and the "
            "failure was then filed as a completed reading of a position worth "
            "nothing. Reported on a 58-row $ASTEROID list where all 58 said "
            "it. A position that could not be read now says nothing at all, "
            "and the card says once that positions are not read on that chain "
            "yet rather than leaving a blank on every row.",
            "<b>“moved 1m before buying” on almost every sleeper.</b> Anything "
            "under two minutes was being rounded up to a minute, and on "
            "Ethereum and Base the approval that precedes a swap lands seconds "
            "before it — so the line appeared for nearly every buyer, "
            "including the ones the bot itself had declined to make that claim "
            "about lower down the same card. It now starts where the alert's "
            "own wording starts, and says “moved 33 minutes before buying” in "
            "the same words as the quote underneath it.",
        ],
        "known": [
            "Average entry, bag and P&amp;L on a dormant row are still "
            "<b>Solana only</b>. The card states that where it applies instead "
            "of implying it with an empty line.",
        ],
    },
    {
        "version": "2026.09.11.125",
        "headline": "/deployerstatus right after a restart",
        "fixed": [
            "<b>/deployerstatus said nothing was waiting right after a "
            "restart</b> — «— waiting · enrichment lag never» — while "
            "thousands were queued. It now reads the queue from the "
            "database until the worker has run.",
            "<b>The newest launch is named by its address</b> when the token "
            "has no symbol yet, instead of «$?».",
        ],
    },
    {
        "version": "2026.09.11.124",
        "headline": "Why launch alerts were quiet — and three fixes",
        "notes": [
            "<b>A diagnostic of the zero-alert stretch.</b> Most launches "
            "stopped before any threshold was reached: the wallet behind them "
            "could not be identified, usually because a free data source was "
            "busy.",
        ],
        "added": [
            "<b>/deployintel → 🔁 Change mode.</b> Choose ACTIONABLE ONLY "
            "(verified buy-and-sell route, Solana today) or ACTIONABLE + "
            "INTELLIGENCE ONLY, which also sends Ethereum, Base, BNB and "
            "Robinhood launches even when tradeability cannot be verified. "
            "The current mode is shown on the panel.",
        ],
        "fixed": [
            "<b>A busy data source no longer loses a launch for good.</b> When "
            "looking up the wallet behind a launch was refused, the launch was "
            "closed as «wallet not identified» on the spot. It now gets up to "
            "three tries, spaced out, while it is still fresh.",
            "<b>/deployerstatus shows detection, enrichment and alerting "
            "separately</b>, including the newest launch it saw.",
            "<b>The «why nothing alerted» diagnosis was wrong for any chat "
            "with a launchpad filter</b> — it reported every launch as "
            "excluded. It now reads the launchpad correctly.",
            "<b>Tracked wallets' own transactions are now kept.</b> The bot "
            "already received them and threw them away, so the «bot» and "
            "«arbitrage» signals had nothing to measure. They now build up "
            "from real activity, starting today.",
        ],
    },
    {
        "version": "2026.09.11.123",
        "headline": "Remove all tracked wallets in one tap",
        "added": [
            "<b>🗑 Remove all on /trackedwallets.</b> One tap, with a check "
            "first, and this chat stops following every tracked wallet. Only "
            "this chat: other chats keep theirs and the wallets stay tracked. "
            "«📋 Follow all» brings them back.",
        ],
        "fixed": [
            "<b>Turning alerts off no longer resets your wallet list.</b> A "
            "chat that had picked its own wallets was quietly following all of "
            "them again after pressing «Turn alerts off».",
        ],
    },
    {
        "version": "2026.09.11.122",
        "headline": "Fixes from a full release check",
        "notes": [
            "<b>A release-candidate audit:</b> every test suite, the live bot "
            "in Telegram, the dashboard page by page, and the launch pipeline "
            "on live chains. These are the things it found.",
        ],
        "fixed": [
            "<b>/remove could drop a wallet another chat still follows.</b> It "
            "only asked the two home groups whether anyone else wanted it. It "
            "now asks every chat that could hear the wallet.",
            "<b>Provider keys could leak into error messages.</b> An error from "
            "a provider address carrying a key was stored, and shown on the "
            "public status page, with part of the key in it. Keys and paths "
            "are now stripped from every stored or shown error.",
            "<b>Muting a launchpad no longer moves the buttons under your "
            "finger.</b> The «Unmute all» row is always there now, so a second "
            "tap lands where you meant it to.",
            "<b>The /deployerstatus queue line said «-13/min»</b>, which reads "
            "as shrinking when it meant the opposite. It now names the two "
            "rates instead.",
            "<b>/deployintel now says what it actually sends</b>: by default "
            "only launches with a verified buy-and-sell route, which today "
            "means Solana.",
            "<b>Retired launchpads such as Moonshot</b> are no longer listed "
            "as unrecognised.",
            "<b>A mistyped dashboard address</b> shows «No page here» instead "
            "of a raw error screen.",
        ],
        "known": [
            "<b>A deployer lookup that hits a provider limit is not retried.</b> "
            "The launch is kept, but its wallet stays unidentified. Retrying "
            "needs queue budget the pipeline does not have yet.",
            "<b>Launches on Ethereum, Base, BNB and Robinhood do not send by "
            "default</b> — no trade route can be verified there.",
        ],
    },
    {
        "version": "2026.09.11.121",
        "headline": "Mute launchpads, find every command, shorter /help",
        "added": [
            "<b>Mute a launchpad from /deployerstatus.</b> Open 🚀 Launchpads "
            "and tap one: 🔔 means its launches alert here, 🔕 means they "
            "don't. Muting one leaves every other launch alerting — including "
            "every Ethereum, Base, BNB and Robinhood launch, which have no "
            "launchpad. «🔔 Unmute all» puts everything back.",
            "<b>Every command now shows up when you type /.</b> /deployintel, "
            "/deployerstatus and /dormantlist worked but never appeared in "
            "the list. Admins also get the admin commands — only in their own "
            "DM with the bot, so a group is never offered commands it would "
            "be refused.",
        ],
        "fixed": [
            "<b>/help is short again.</b> Every page fits a phone screen: "
            "what it does, the commands, and the few things worth knowing. "
            "«📖 All commands» lists everything in one place, and each "
            "command there runs when tapped.",
            "<b>The launches help page was out of date.</b> It said every "
            "launch is seen when its pool appears; Ethereum, Base and "
            "Robinhood see launches at creation. It also left out the "
            "«Rich-funded early buy» trigger. Both now come from the code.",
        ],
        "known": [
            "<b>Telegram caches the command list.</b> If / still shows the "
            "old list, close and reopen the chat.",
            "<b>The last launchpad left on cannot be muted.</b> To stop "
            "launch alerts entirely, use /deployintel → Disable.",
        ],
    },
    {
        "version": "2026.09.11.120",
        "headline": "Stonk.fun is back, and launchpads are actually read",
        "notes": [
            "<b>A finalisation pass on launch detection.</b> The platform "
            "list was right; the reading of it was not — most live launches "
            "were being saved with no platform at all.",
        ],
        "added": [
            "<b>Stonk.fun is back as a supported launchpad.</b> It was "
            "removed as «named by no provider», which was true of one data "
            "source only. Jupiter names it on a large share of fresh Solana "
            "launches. Stonk launches run on LaunchLab's program, so the "
            "chain proves LaunchLab and Jupiter's label says which front end "
            "— both are shown.",
            "<b>/deployintel now has a 🚀 Launchpads selector.</b> Tick the "
            "platforms you want. «All platforms» ticks every one; «Any» "
            "removes the filter and also lets through launches no platform "
            "could be established for. Those two are not the same thing.",
            "<b>The dashboard has a Launchpads tab</b> beside Alerts, "
            "Detected, Deployers and Unresolved: per platform, how many "
            "launches, how sure we are, when it last saw one, and any label "
            "a provider gave that matches no platform we support.",
        ],
        "fixed": [
            "<b>Most launches were being saved with no platform.</b> The "
            "platform label was never actually fetched, and the pool's venue "
            "was thrown away on arrival. Both are now kept. On a live test "
            "run, unattributed launches went from 27 of 58 to 2 of 71.",
            "<b>Bonk.fun and Jupiter Studio labels were not recognised.</b> "
            "Jupiter writes «letsbonk.fun» and «jup-studio»; the list had "
            "«letsbonk» and «jup studio». Labels are now matched ignoring "
            "dots, dashes, spaces and case.",
            "<b>A launch's platform can no longer get weaker on a "
            "re-check.</b> A later, lower-confidence reading used to replace "
            "a chain-verified one. The stronger one now stays.",
            "<b>/deployerstatus no longer calls a platform «not detected» "
            "when it simply had nothing to read.</b> With no labels read, it "
            "says we cannot tell — not that the platform was quiet.",
            "<b>Webhook secrets are now checked in constant time</b>, so "
            "they cannot be guessed a character at a time by timing "
            "requests.",
            "<b>Two database reads no longer get slower as the record "
            "grows.</b> Every collection pass counted the whole deployments "
            "table twice, and the dashboard's funnel scanned all of it even "
            "for a one-hour window.",
        ],
        "known": [
            "<b>Stonk.fun and Jupiter Studio are identified by Jupiter's "
            "label, not by the chain.</b> Neither has a program of its own. "
            "If Jupiter does not label a launch, it is recorded as LaunchLab "
            "or Meteora DBC — which is still true.",
            "<b>Bags.fm and Boop.fun were quiet in every test window.</b> "
            "Their programs are known and checked; «not detected» there "
            "means no launches were seen, not that detection is missing.",
        ],
    },
    {
        "version": "2026.09.11.119",
        "headline": "Five launchpads, not eighteen",
        "notes": [
            "<b>A cleanup pass: the launchpad list was too long and half of "
            "it was decorative.</b>",
        ],
        "fixed": [
            "<b>The launch platform list is now the five that matter</b> — "
            "Pump.fun, Bonk.fun / LaunchLab, Bags.fm, Boop.fun and Meteora "
            "DBC — plus Jupiter Studio, which is kept only because it "
            "genuinely issues tokens.",
            "<b>Printr, Moonit, Dexlab, Moonshot, Stonk.fun, tren.ch, "
            "Heaven, Believe, Daos.fun, Virtuals and Token Mill are gone "
            "from the selector</b>, from the status command and from "
            "filtering. No dead checkboxes left behind.",
            "<b>Jupiter routing is no longer a launch platform at all.</b> A "
            "token trading through Jupiter says nothing about who made it. "
            "The refusal is now a rule rather than a list entry, so deleting "
            "the entry could not quietly re-enable it.",
            "<b>Bonk.fun and LaunchLab are one entry, not two.</b> They "
            "share the same issuance program, so the chain cannot tell them "
            "apart — and two entries would have been two names for one piece "
            "of evidence, which is a filter that matches the wrong thing.",
        ],
        "known": [
            "<b>Old records keep the name they were saved with.</b> A launch "
            "recorded as Printr still reads «Printr» — it was true when it "
            "was written. Those platforms simply cannot be chosen or "
            "attributed to any more.",
        ],
    },
    {
        "version": "2026.09.11.118",
        "headline": "Eight launchpads identified from the chain, not two",
        "notes": [
            "<b>A proper discovery pass, after the first one stopped too "
            "early.</b> The earlier sample was one minute of one feed — it "
            "proved Pump.fun and nothing about anything else.",
        ],
        "added": [
            "<b>Eight launch platforms are now identified from the token's "
            "own creation transaction</b>: Pump.fun, Bonk.fun / LaunchLab, "
            "Boop.fun, Bags.fm, Printr, Meteora DBC, Moonit and Dexlab. Each "
            "one was confirmed by reading real launches from that platform "
            "and checking the program appears in every one of them and in no "
            "other platform's.",
            "<b>Every entry records how many launches confirmed it</b>, so "
            "you can weigh Boop's six against Dexlab's one instead of being "
            "told both are «verified».",
            "<b>Jupiter is now two things.</b> Routing creates nothing and "
            "can never be a token's origin. Jupiter Studio genuinely issues "
            "— through Meteora DBC, so the chain names DBC and only a "
            "provider label can say the front end was Studio.",
        ],
        "fixed": [
            "<b>«Not detected» was covering two different situations.</b> A "
            "platform whose program we know, checked, and saw nothing from is "
            "a fact about the platform. One whose program we never confirmed "
            "is a fact about us. They now read NOT_DETECTED and UNVERIFIED — "
            "the first says the launchpad was quiet, the second says we "
            "cannot tell.",
        ],
        "known": [
            "<b>Moonshot has no program of its own.</b> Seven launches read, "
            "no exclusive program — it issues through Meteora DBC. The chain "
            "says Meteora; only a provider label can say Moonshot.",
            "<b>Stonk.fun and tren.ch are not listed by any data source we "
            "use.</b> They report UNVERIFIED, which means we cannot tell — "
            "not that they are inactive.",
            "<b>Dexlab rests on a single launch.</b> Treat it as provisional.",
        ],
    },
    {
        "version": "2026.09.11.117",
        "headline": "Which launchpad, and /deployerstatus",
        "notes": [
            "<b>Launch-platform surveillance, built on what the providers can "
            "actually prove.</b>",
        ],
        "added": [
            "<b>/deployerstatus — is RayTrack catching launches right "
            "now?</b> A different question from «did anything alert», and one "
            "the health command could not answer. It leads with two numbers: "
            "how old the newest thing we SAW is, and how long the oldest "
            "thing waiting has waited. The first says whether the feed is "
            "broken; the second says the feed is fine and the expensive half "
            "is behind. Tabs for chains, launchpads, providers and sources, "
            "and they edit the message rather than sending five.",
            "<b>Launches are now attributed to a launch platform</b> — from "
            "the program the creation transaction actually ran, or from an "
            "index that read the chain. Never from the token's name. A token "
            "called «pumpcoin» proves nothing, and the attribution function "
            "has no way to be passed a name at all.",
            "<b>You can filter alerts by launch platform.</b> It narrows "
            "rather than replaces — «Pump.fun + rich deploy» means both, and "
            "selecting a platform still needs one of your wallet triggers to "
            "match.",
        ],
        "known": [
            "<b>Only Pump.fun and Meteora DBC are confirmed from the chain "
            "itself.</b> Across 36 live launches sampled, those were the only "
            "two seen. The other eight platforms are in the list and are "
            "attributed only when an index names them — /deployerstatus says "
            "NOT DETECTED for them rather than showing green because a "
            "checkbox exists.",
            "<b>Jupiter is deliberately never attributed as a creator.</b> It "
            "routes between venues and creates nothing, so a token can never "
            "have come «from» it. Its data is used heavily — as evidence "
            "about other platforms.",
        ],
    },
    {
        "version": "2026.09.11.116",
        "headline": "Four readers of one table; one of them knew the name",
        "notes": [
            "<b>The same missing-ticker problem, in the settings panel.</b>",
        ],
        "fixed": [
            "<b>«Track this token» over a bare contract address.</b> The "
            "panel you reach by pressing Stop could not name the token, while "
            "the update card you pressed Stop ON had just called it $world. "
            "One of the four ways the bot reads a subscription filled in the "
            "name from the token record and the other three did not. All four "
            "now share one reader, so a fifth cannot be added without it.",
            "<b>And when nothing knows the ticker, the heading is the short "
            "address</b> rather than the words «this token» — which name "
            "nothing on a screen already full of hex. The full address is "
            "still printed underneath for copying.",
        ],
    },
    {
        "version": "2026.09.11.115",
        "headline": "The card knew the ticker and printed the address",
        "notes": [
            "<b>A follow-on from the tracking fixes.</b>",
        ],
        "fixed": [
            "<b>Tracking updates were headed by a shortened contract address "
            "instead of the token name.</b> A subscription started from a "
            "pasted address stores no ticker, and nothing had audited the "
            "token — but the market reading taken on the very same check knew "
            "it. The card reads «$PUMP · Pump Science» now rather than "
            "«EygStH…pump».",
            "<b>And it remembers.</b> The ticker is written back to the "
            "subscription and to the token record, so the watchlist and every "
            "other card stop rediscovering it. A later blank reading can "
            "never wipe a name that is already known.",
        ],
    },
    {
        "version": "2026.09.11.114",
        "headline": "The same tracking update, every fifteen minutes",
        "notes": [
            "<b>Reported with a screenshot, and it was two bugs.</b>",
        ],
        "fixed": [
            "<b>A token that moved once told you about it forever.</b> The "
            "move is measured against where tracking started, and nothing "
            "remembered that it had already been mentioned — so a token 52.7% "
            "below its starting price was still 52.7% below it on the next "
            "check, and the one after. At a fifteen-minute cadence that is "
            "the same sentence every fifteen minutes until tracking runs out. "
            "You now hear about a move once, and again only if it moves "
            "another full threshold.",
            "<b>The update card told you to go and find the token.</b> It "
            "ended «Open the token to change or stop it» and carried no "
            "buttons at all. Stop, Pause and Edit alerts are on the card now.",
            "<b>«Tracking expires in expired»</b> — the same wording bug that "
            "was fixed on the other cards, still on this one.",
        ],
        "known": [
            "<b>Below about -85%, further falls are not reported.</b> A move "
            "is a percentage of the starting price, so once a token is down "
            "88% there is not another 25% of it left to fall. It errs towards "
            "silence about something already reported as down 88%.",
        ],
    },
    {
        "version": "2026.09.11.113",
        "headline": "Asking a provider that just said no",
        "notes": [
            "<b>One fix, for the largest single failure in the deployment "
            "pipeline.</b>",
        ],
        "fixed": [
            "<b>A third of all attempts to identify a deployer were being "
            "rate-limited</b> — 7,233 of 22,442. Every one after the first in "
            "a given window was a request we already knew would be refused, "
            "because the refusal before it had just said so. Each one also "
            "used up an enrichment slot, and then the same token came back "
            "later to use another.",
            "<b>The bot now waits out a refusal instead of leaning harder.</b> "
            "A provider saying no is about the provider for the next few "
            "seconds, not about the token that happened to ask — which is "
            "exactly how market data has worked here for a while. The token "
            "is untouched: it comes back with the same answer it would have "
            "got, having cost nothing, and the freed slots go to chains that "
            "are answering.",
            "<b>Held per provider, not globally.</b> Solana being busy says "
            "nothing about Ethereum, and a shared pause would quietly stop a "
            "chain that was working fine.",
        ],
        "known": [
            "<b>This does not make more deployments resolvable.</b> It stops "
            "spending the budget discovering the same refusal repeatedly. A "
            "token whose history has aged out is still out of reach.",
        ],
    },
    {
        "version": "2026.09.11.112",
        "headline": "Ten calls to price ten tokens became one",
        "notes": [
            "<b>A correctness pass on the Telegram side.</b> Nothing about "
            "what the bot decides has changed — this is what it costs and "
            "what it says.",
        ],
        "fixed": [
            "<b>/watchlist asked Jupiter once per token.</b> Jupiter's search "
            "takes several at once — checked against the live endpoint first, "
            "because the equivalent DexScreener endpoint LOOKS like it does "
            "and quietly returns partial data. A ten-token list that has to "
            "reach that far went from ten calls to two.",
            "<b>The whole worst case is 13 calls instead of 21</b> for ten "
            "tokens, and <b>zero</b> when the stored readings are recent.",
        ],
        "known": [
            "<b>A token nothing has stored still costs a call.</b> The list "
            "asks the cheapest index first and stops as soon as one answers.",
        ],
    },
    {
        "version": "2026.09.11.111",
        "headline": "Six things the bot was saying that were not true",
        "notes": [
            "<b>A Telegram pass: bugs you could see on a phone, and one you "
            "could not.</b> Nothing about how alerts are decided has "
            "changed.",
        ],
        "fixed": [
            "<b>«Tracking: active · expires in expired».</b> Two different "
            "cards printed it, from the same helper. And a subscription with "
            "no recorded end date took the same path — so «we do not know "
            "when this stops» and «this has already stopped» read "
            "identically, on the line you check to find out whether your "
            "alerts are still running.",
            "<b>The watchlist never said which chain a token was on.</b> An "
            "address looks identical on Ethereum, Base, BNB and Robinhood, so "
            "the row left you to guess — and the guess decides which explorer "
            "you open.",
            "<b>Watchlist buttons were too long to read on a phone.</b> "
            "«🔕 SUPERLONGTICKERNAME — set alerts» is 34 characters, so the "
            "part that gets cut is the ticker — the only part that says which "
            "row it is. The «set alerts» was on every button of a keyboard "
            "where every button sets alerts.",
            "<b>Opening /watchlist spent a market lookup per token.</b> It "
            "reads the stored reading first now and only asks a provider for "
            "what is missing or older than ten minutes — so the list still "
            "works while DexScreener is refusing us, which is exactly when "
            "you are most likely to open it.",
            "<b>Stop tracking sat a thumb's width from Pause.</b> Three "
            "controls across a phone; the destructive one has its own row "
            "now.",
            "<b>Every Telegram failure looked the same internally.</b> A "
            "timeout, a chat that no longer exists, a message you deleted and "
            "a rate limit all arrived as «failed». They need opposite "
            "responses, and re-tapping the tab you are already on — which "
            "Telegram calls an error — was being logged as one every time.",
        ],
        "known": [
            "<b>Long fact lines still wrap on a narrow phone.</b> The chain "
            "and the market cap come first, so the important half is on the "
            "first line.",
        ],
    },
    {
        "version": "2026.09.11.110",
        "headline": "The dashboard got faster, and the home page got shorter",
        "notes": [
            "<b>A finalisation pass: nothing new, several things cheaper and "
            "clearer.</b> The intelligence is untouched — this is about what "
            "the dashboard costs to leave open and how long it takes to read.",
        ],
        "fixed": [
            "<b>/health was running about three hundred database queries per "
            "request.</b> It read one row per candidate and then asked, once "
            "per candidate per room, whether a card had already gone out — so "
            "adding a room made the health check slower. Both are one query "
            "now: <b>254 down to 24</b>, and it no longer grows with the "
            "number of rooms.",
            "<b>The deployment alerts table asked the database once per "
            "row.</b> A busy window was up to five hundred queries to draw "
            "one table. Now one.",
            "<b>A wallet's five time windows were five separate reads</b>, "
            "and five of the twenty queries were the same open-position count "
            "asked five times. They are read once and sliced, which is also "
            "more honest — all five now describe the same moment rather than "
            "five moments up to a refresh apart.",
            "<b>The unresolved deployments list said «pending» about rows it "
            "had already decided on</b>, while the column beside it said «an "
            "existing token minting». Two columns contradicting each other "
            "about one row. Each answers its own question now.",
            "<b>One explorer page was being fetched twice per launch.</b> "
            "Two checks wanted two fields out of the same response and each "
            "asked for it separately — against the provider that already "
            "refuses about one call in six, where a refusal costs a deployer "
            "nobody can then name.",
            "<b>Long values overflowed the watch cards.</b> A nine-figure "
            "market cap or a long ticker pushed the countdown off the edge.",
            "<b>«Cache hits: 0» was not a measurement.</b> It appeared "
            "against every provider across eighteen thousand calls because "
            "nothing was counting them. The caches that do save calls now "
            "report it, and a provider nobody counts says so instead of "
            "showing a zero.",
        ],
        "added": [
            "<b>The watchboard shows what a trader looks at.</b> Market cap "
            "now, market cap when the watch started, the change between them, "
            "and liquidity — from readings already stored, so opening the "
            "page still costs nothing. Each card says how old its reading is, "
            "and a token nobody has read says so rather than showing zero.",
            "<b>The command centre is one request instead of ten.</b> It was "
            "six polling loops on six clocks — about 790 requests an hour "
            "from a single open tab, showing six moments as one picture.",
            "<b>And it leads with six numbers and four tables.</b> Active "
            "watches, alerts today, new deployments, interesting wallets, "
            "tracking, system health — then live alerts, interesting "
            "deployments, wallets to watch, and anything wrong. The chain "
            "tables and provider counters moved to the pages that already "
            "owned them.",
            "<b>«When will I get an alert?» is eight short lines and a "
            "table.</b> It was five cards of prose. Same rules, still "
            "generated from your live settings — the full policy is behind "
            "«show details».",
            "<b>Pages stopped refetching things that cannot change.</b> A "
            "finished scan was being reloaded every minute; so was a "
            "ninety-day history and an alert that is frozen the moment it is "
            "sent.",
        ],
        "known": [
            "<b>Cache hit counting covers DexScreener, Helius and GMGN.</b> "
            "The others report it as not measured rather than as zero.",
        ],
    },
    {
        "version": "2026.09.11.108",
        "headline": "Two settings were answering the same question differently",
        "notes": [
            "<b>Small corrections to the alert safety work, no new "
            "features.</b> Everything here is about the cards saying exactly "
            "what was established and nothing more.",
        ],
        "fixed": [
            "<b>Two settings were deciding the same thing in opposite "
            "directions.</b> One said a route had to be verified before an "
            "alert; the other decided what a card gets called. With the first "
            "on, an unverified launch was dropped; with it off, the same "
            "launch was kept as intelligence — and nothing on the card told "
            "you which had happened. The overlapping one is gone.",
            "<b>«The sell leg was refused» was claiming more than was "
            "known.</b> What actually happens is that the buy routes and the "
            "sell leg does not ANSWER. Those are different findings, and the "
            "stronger one was being reported. It now says sellability is "
            "UNVERIFIED, and a genuinely confirmed sell failure is a separate "
            "thing this build cannot yet produce at all.",
            "<b>Cards no longer print internal words like «not checked».</b> "
            "A card that says only that tells you less than saying nothing. "
            "Every card now reads VERIFIED, UNVERIFIED, NOT VERIFIABLE or "
            "FAILED — and says what that means for the alert in the same "
            "line.",
            "<b>«NOT VERIFIABLE» is now its own answer.</b> A chain where no "
            "route can be quoted has not failed a check — there was no check "
            "to fail. Calling that a failure blamed the token for a gap in "
            "what we can see.",
        ],
        "known": [
            "<b>Only Solana can be verified.</b> Ethereum, Base, BNB and "
            "Robinhood are recorded as intelligence-only and send nothing "
            "unless you turn that on.",
            "<b>LP lock status still cannot be established anywhere.</b> "
            "Reported as unknown, which is not the same word as unlocked.",
            "<b>A quote proves a route exists, not that a sale will go "
            "through.</b> No card will ever call a token safe.",
        ],
    },
    {
        "version": "2026.09.11.107",
        "headline": "Cards now say what to do, not only what was found",
        "notes": [
            "<b>A card like this used to go out as normal:</b> «SIGNAL 98 "
            "EXCEPTIONAL / TRADEABLE: not checked / RISK: not checked». Every "
            "line was true. Together they told you nothing about whether to "
            "act — and the card looked exactly like one where everything HAD "
            "been checked.",
        ],
        "added": [
            "<b>Every deployment card now carries an ALERT line.</b> "
            "ACTIONABLE — a route was verified and the risk policy passed. "
            "INTELLIGENCE ONLY — worth recording, not something to act on. "
            "BLOCKED — a confirmed condition refused it. You are never left "
            "working out what the score meant.",
            "<b>A verified route is now required before a card is called "
            "actionable</b>, on any chain that can actually check one. A buy "
            "that routes with a sell leg that does not is no longer sent by "
            "default — it is recorded as unverified, which is deliberately "
            "not the same claim as «this is a honeypot».",
            "<b>The card explains the deployer and the token separately.</b> "
            "WHY is about the wallet. TRADE / RISK is about the token. They "
            "were running together, so the trade evidence read as the reason "
            "the deployer was interesting.",
        ],
        "changed": [
            "<b>Solana is the only chain that can produce an actionable "
            "alert.</b> It is the only one where a buy and a sell can be "
            "quoted. Ethereum, Base, BNB and Robinhood are recorded as "
            "intelligence-only and <b>send nothing by default</b> — there is "
            "no way to check a route there, and dressing that up as a trade "
            "is what this release exists to stop. One setting turns those "
            "back on, labelled honestly, and the Alerts page says so.",
            "<b>The alert history no longer looks like it is repeating "
            "itself.</b> «FLY first-ever deploy» twice was one launch sent to "
            "two rooms, and nothing on the page said so. One row now, with "
            "how many rooms got it — and a send that was refused is counted "
            "as a room, never as a delivery.",
            "The route is described as what it actually is — a Jupiter route "
            "— rather than named after any particular app.",
        ],
        "known": [
            "<b>Only Solana can be verified.</b> Everything else is "
            "intelligence-only until a provider exists that can quote those "
            "chains.",
            "<b>LP lock status still cannot be established anywhere.</b> "
            "Reported as unknown, which is not the same word as unlocked.",
            "<b>A quote proves a route exists, not that a sale will go "
            "through.</b> Nothing here simulates a real trade, and no card "
            "will ever call a token safe.",
        ],
    },
    {
        "version": "2026.09.11.106",
        "headline": "A high score on a deployer is not a verdict on the token",
        "notes": [
            "<b>The number you have been reading was answering a different "
            "question.</b> A deployment signal says how interesting the "
            "WALLET is. It has never said whether the thing that wallet "
            "launched can be bought and sold, and the two were arriving as "
            "one figure — which is how a 98 out of 100 ended up printed over "
            "a token with no way out of it.",
        ],
        "added": [
            "<b>Every deployment alert now carries three separate answers.</b> "
            "DEPLOYMENT SIGNAL — how interesting the deployer is. "
            "TRADEABILITY — whether a route was found in both directions. "
            "RISK — what is obviously wrong with the token. They are printed "
            "apart because they are not the same judgement, and the card says "
            "outright that the signal is not a trade rating.",
            "<b>Sellability is checked by quoting the way out, not just the "
            "way in.</b> A buy is quoted, then a sell of exactly what that buy "
            "would produce. On live launches this separates tokens that route "
            "both ways from ones that only route inward.",
            "<b>A block list of three, and everything else warns.</b> An alert "
            "is stopped only when the venue itself refuses the token, when "
            "there is no market at all, or when the pool is nominal. A refused "
            "sell leg warns instead: a pool minutes old may simply not have "
            "its reverse leg indexed yet, and one check cannot tell that from "
            "a real restriction. There is a setting to make it a block.",
            "<b>Every card now lists what was NOT checked.</b> A check that "
            "did not run is named rather than quietly left out, because an "
            "absent check and a passed one look identical when one of them is "
            "simply missing from the card.",
            "<b>The dashboard shows tradeability and risk as columns</b> beside "
            "the signal, a walk of where deployments stop, and a generated "
            "answer to «when will I get an alert?» that now includes the "
            "security half.",
        ],
        "fixed": [
            "<b>«Qualified: 40» was counting wallets nothing is known about.</b> "
            "It meant «not rejected» and was read as «these are good», so a "
            "wallet with three trades sat in the same number as one with a "
            "two-year record. Split into usable and needs-more-evidence.",
            "<b>Search could not find a deployment at all.</b> A contract that "
            "was spotted but never alerted on has no alert row, so pasting its "
            "address returned nothing — which reads as «never seen», the one "
            "thing the deployment record exists to answer.",
            "<b>The token list offered three chains of five</b>, so BNB and "
            "Robinhood could not be filtered to at all.",
            "Eleven ranking tabs are now grouped under the four questions they "
            "answer.",
        ],
        "known": [
            "<b>Both routes can only be verified on Solana.</b> No free way "
            "exists to quote a trade on Ethereum, Base, BNB or Robinhood, so "
            "those chains report tradeability as not measurable rather than "
            "guessing. That is a gap, not a fault, and the card says which.",
            "<b>LP lock status cannot be established anywhere.</b> It is "
            "reported as unknown on every chain, and unknown is deliberately "
            "not the same word as unlocked.",
            "<b>A quote proves a route exists, not that a transfer will "
            "succeed.</b> Nothing here simulates an actual trade. No card will "
            "ever call a token safe.",
        ],
    },
    {
        "version": "2026.09.11.105",
        "headline": "The dashboard explains itself",
        "added": [
            "<b>Coverage now answers “what can RayTrack actually see?”</b> "
            "A grid of every chain against every signal, marked FULL, POOL "
            "ONLY or UNSUPPORTED — with a legend saying outright that "
            "unsupported is a limit, not a fault waiting to be fixed.",
            "<b>Health leads with what is wrong.</b> Each part of the "
            "pipeline gets a state and one sentence saying why, above the "
            "counters rather than buried in them.",
            "<b>API usage says where the calls went</b>, per operation, so "
            "there is something to act on rather than one total per provider.",
            "<b>A glossary</b> behind the terms that cannot be guessed — "
            "Trust, Discovery Value, Early Entry, Bot Risk and the rest — "
            "each saying what a high value means.",
        ],
        "changed": [
            "Repeated provider failures are collapsed into one line with a "
            "count and a first/latest, so a rate-limited hour no longer "
            "buries everything else under forty identical rows.",
            "The deployment tables now show what was SEEN, what could be "
            "ESTABLISHED and what the alert pipeline decided as three "
            "separate columns, in plain language, with the internal code in "
            "the tooltip.",
        ],
        "fixed": [
            "The new health panel crashed on a fresh store and rendered as "
            "a single stack trace. Found by opening the page.",
        ],
    },
    {
        "version": "2026.09.11.104",
        "headline": "A spammer pausing for ten minutes was not a dormant whale",
        "fixed": [
            "<b>“RICH DORMANT DEPLOY — last deploy: 0 days ago”.</b> "
            "Dormancy is judged against a wallet’s own rhythm, which is "
            "right, but nothing stopped that rhythm being measured in "
            "minutes. A wallet minting a token every couple of minutes that "
            "paused for ten came out 5x its usual gap, and was announced as "
            "a dormant deployer at 88/100. A wallet that deployed within the "
            "last few days is no longer dormant at any ratio.",
            "<b>The “$6.4M deployer” could not have sold $6.4M.</b> "
            "Reading that wallet directly: one position, 100% of the "
            "portfolio, $1.24M of a token whose entire pool held $39.8k. "
            "Printing a token and holding the supply makes any index quote a "
            "market cap. A portfolio that is one illiquid bag is now "
            "reported as unknown rather than as wealth — and a wallet "
            "holding SOL is unaffected.",
            "<b>The deployer address is now on the card in full</b>, the way "
            "the contract already was. The copy button only works on newer "
            "Telegram clients; a tap-to-copy block works everywhere.",
            "A card listed “funding trace” twice in what it had not "
            "checked.",
        ],
        "known": [
            "These were rugs with real-looking numbers. The two guards above "
            "remove the specific shape that produced them; a token with "
            "genuine liquidity and a genuinely dormant deployer still "
            "alerts, which is the point.",
        ],
    },
    {
        "version": "2026.09.11.103",
        "headline": "USDC was in the deployment record, and it should not have been",
        "fixed": [
            "<b>Established tokens were being recorded as new deployments.</b> "
            "The chain-wide scan watches for tokens minting, which is what a "
            "token does when it is created — and also what an ordinary token "
            "does every day. Checked against the explorer, essentially none "
            "of what that scan was finding were actual launches. A mint is "
            "now stored as an observation and only becomes a deployment when "
            "something independent confirms it.",
            "<b>A token that mints twice cannot be new both times.</b> That "
            "costs nothing to notice and it now rejects the bulk of the "
            "feed before anything is spent on it.",
        ],
        "changed": [
            "<b>Expensive wallet research is earned rather than automatic.</b> "
            "Pricing a wallet and tracing its funding used to happen for "
            "every candidate, including pools with a few dollars in them. It "
            "now happens for confirmed launches, wallets already on record, "
            "and pools big enough to matter — so the same provider budget "
            "examines about three times as many candidates.",
            "The deployment page separates what was SEEN from what was "
            "ESTABLISHED: a mint, a pool and a confirmed creation are three "
            "different things and no longer share one label.",
        ],
        "known": [
            "The queue still receives more than it can examine. This pass "
            "attacks the cost per candidate rather than the arrival rate.",
        ],
    },
    {
        "version": "2026.09.11.102",
        "headline": "Deployers stop going unknown just because the queue was busy",
        "fixed": [
            "<b>A deployment waiting in the queue could become unreadable.</b> "
            "Finding who launched a token meant searching recent chain "
            "history, and Ethereum only serves about thirteen minutes of it — "
            "so anything that waited longer came back “deployer "
            "unknown” even though the answer had been in front of us the "
            "whole time. The creation transaction is now saved when the launch "
            "is first seen, and reading it back works at any age.",
            "<b>A rate-limited provider looked like a rejected deployment.</b> "
            "A 429, a chain that cannot answer at all, and a genuinely unknown "
            "deployer were one indistinguishable line. They are separate "
            "states now, and the dashboard says which ones mean “we could "
            "not look” rather than “we looked and said no”.",
            "<b>The Deployers tab only listed wallets that had alerted</b>, so "
            "during a quiet spell it was empty while thousands of discovered "
            "deployers sat in the record. It lists what was discovered now, "
            "with a filter for the ones that alerted.",
            "<b>One DexScreener rate limit no longer causes twenty more.</b> "
            "A refusal parks it briefly and everything falls back to the "
            "providers that are answering.",
        ],
        "changed": [
            "The deployment page said detection was “a new-pool feed "
            "across all five chains”. Three chains see the launch itself "
            "now; Solana and BNB genuinely cannot, and the page says which is "
            "which rather than describing them all the same way.",
        ],
        "known": [
            "The queue still receives more than it can examine, so some "
            "deployments are recorded and never enriched. What changed is "
            "that waiting no longer destroys the answer for the chains that "
            "detect launches directly.",
        ],
    },
    {
        "version": "2026.09.10.101",
        "headline": "Three thresholds were refusing deployments they were "
                    "never meant to judge",
        "fixed": [
            "<b>A rich wallet waking up after 14 months was refused for "
            "having no traceable funder.</b> The funding threshold applied to "
            "every trigger, not just the funding one — so a dormant deploy, a "
            "first-ever deploy and a plain rich deploy all had to clear a bar "
            "about somebody else's money. Most deployers have no traceable "
            "non-CEX funder and two chains cannot look for one at all.",
            "<b>The rich-wallet-funds-a-fresh-wallet pattern could never "
            "fire.</b> An $8.4M wallet funding a fresh one that deploys three "
            "minutes later came back “worth $420 is under $50,000” "
            "— the deployer being poor is the whole point of that pattern, "
            "and the rich party is the funder.",
            "<b>A provider having a bad minute cost a deployment 21 points.</b> "
            "A funding trace that could not run scored the same as one that "
            "ran and found nothing, so a refused explorer read as a finding — "
            "and on the two chains that can never trace funding, every "
            "candidate carried that penalty forever.",
        ],
        "known": [
            "Deployer resolution still fails once a candidate has waited "
            "longer than its chain can serve logs for — 12.8 minutes on "
            "Ethereum, against a queue running hours behind. That is the "
            "largest remaining gap and it is written up in the production "
            "report rather than guessed at.",
        ],
    },
    {
        "version": "2026.09.10.100",
        "headline": "Three things the last note said were fixed, and were not",
        "notes": [
            "<b>This one is a correction.</b> The last update claimed the "
            "backlog could no longer starve anything, that the clearance "
            "estimate was measured rather than assumed, and that a refused "
            "Telegram send was no longer counted as a delivered alert. A "
            "verification pass against the live bot found all three still "
            "broken. They are fixed now.",
        ],
        "fixed": [
            "<b>Messages Telegram refused were counted as alerts.</b> The "
            "refusal check recognised only one of the two shapes a send can "
            "return — and not the one this bot uses. A card blocked by a room "
            "still raised the delivered count and marked the launch "
            "announced. Delivery is now proved by the message id Telegram "
            "returns, and a card nobody received is no longer reported as a "
            "duplicate ever after.",
            "<b>The oldest waiting launches were never examined.</b> Slots "
            "were held for the longest waiters, but the shortlist they were "
            "drawn from had already been cut by score — so with thousands "
            "queued, the oldest was not on it. Measured live: the age of the "
            "oldest waiting launch rose by one second per second for "
            "twenty-five minutes.",
            "<b>A token found before it had a pool was never revisited.</b> "
            "Seeing a token first is the whole point of watching launches "
            "rather than pools; but once set aside as untradeable, nothing "
            "brought it back when liquidity arrived. About a third of "
            "everything examined sat in that state.",
            "<b>The view explaining why nothing alerted could not see the "
            "reason.</b> It read from the record of sent alerts, which by "
            "definition holds nothing for a launch that was not sent — so it "
            "answered \"not enough was known\" for everything. It now reads "
            "the verdict recorded at the time, and immediately showed a "
            "launch that had qualified and been turned down on a score "
            "floor.",
            "<b>A room could be refused a card for a trigger it had switched "
            "off</b>, when one it had switched ON also matched. One "
            "assessment is shared between rooms to keep costs down, and its "
            "label was being applied to everybody.",
            "<b>A launch whose analysis failed was never retried.</b> The "
            "retry schedule existed and could not run: a failed candidate was "
            "excluded from the queue it was waiting in.",
        ],
        "changed": [
            "<b>The backlog no longer claims a clearance time it cannot "
            "meet.</b> It divided the queue by the rate of work and reported "
            "five and a half hours — assuming nothing else ever arrived, "
            "while forty launches arrived a minute against ten examined. It "
            "now measures arrivals and says plainly that at this rate the "
            "backlog does not clear.",
            "Detected and genuinely new are now separate counts. The stored "
            "counter had been counting every row it touched, so it always "
            "equalled the number detected: about 164 seen a minute, 39 new.",
        ],
        "known": [
            "<b>BNB cannot produce a deployment alert.</b> Not a setting — "
            "there is no free way to trace who funded a wallet there, leaving "
            "two measurable things about a deployer where three are needed to "
            "score. It still identifies and records who deployed. Solana is "
            "unaffected and does alert.",
            "<b>Analysis cannot keep up with detection.</b> Forty launches "
            "arrive a minute, ten can be examined. Everything is kept either "
            "way, but one nobody reaches within a day leaves the queue "
            "unexamined, and about one in five ages past being worth a card "
            "while it waits.",
            "<b>About half of all launches have no identifiable deployer.</b> "
            "The single biggest reason you are not seeing cards. No bar was "
            "lowered to compensate.",
        ],
    },
    {
        "version": "2026.09.10.99",
        "headline": "Nothing alerted, and now it says why",
        "added": [
            "<b>Every deployment now ends with a reason.</b> A pass that "
            "examined twelve and sent nothing used to look identical whether "
            "the scores were just under the line, the deployers were known "
            "bots, or your chat had the wrong chain ticked. Each candidate "
            "now records what happened to it — and separately, what "
            "happened for each room, because two rooms can rightly disagree "
            "about the same launch.",
            "A <b>diagnostic view</b> that replays the last hundred examined "
            "deployments against your current settings and tells you exactly "
            "why each one did or did not qualify. It sends nothing and costs "
            "nothing to run.",
            "<b>The backlog can no longer starve anything.</b> A candidate "
            "gains priority the longer it waits, a couple of slots each pass "
            "are held for the longest waiters whatever they score, and "
            "anything nobody could get to within a day leaves the queue "
            "— while staying in the database forever, because the record "
            "of who deployed what is the point.",
            "The health page now reports the queue depth, the oldest waiting "
            "candidate, and <b>how long the backlog would actually take to "
            "clear</b> at the rate recent passes have managed — measured, "
            "not assumed.",
        ],
        "fixed": [
            "<b>A failed Telegram send was counted as a delivered alert.</b> "
            "The error was caught, logged and then ignored, and the alert "
            "counter went up anyway — so the one number telling you the "
            "feature worked was the one number that could not tell you it had "
            "not. Sends and successes are now counted separately, and "
            "Telegram refusing a message (which it does without raising an "
            "error) is counted as the failure it is.",
            "The reason a deployment failed to qualify was computed and then "
            "discarded one line later.",
        ],
    },
    {
        "version": "2026.09.10.98",
        "headline": "The new deployment feed was finding launches and then ignoring them",
        "added": [],
        "fixed": [
            "<b>Tokens spotted before they had a pool were recorded and then "
            "never looked at.</b> The filter that decides what is worth "
            "examining asks \u201ccan this be bought yet\u201d \u2014 and a "
            "token found the moment it is created cannot be, by definition. So "
            "the feed built to catch launches early was throwing away "
            "everything it caught. Those are now examined for who deployed "
            "them, and still never alerted, because a card about a token "
            "nobody can buy is noise.",
            "<b>A $3.1M pool was dismissed for having no liquidity.</b> Two "
            "facts the feed works out on arrival \u2014 is it tradeable, is it "
            "fresh \u2014 were lost when a deployment waited in the queue "
            "instead of being examined immediately.",
            "<b>Early-detected launches were starved by the ones with pools.</b> "
            "A token with no pool has no liquidity to be ranked on, so it lost "
            "every time. A few slots are now held back for them \u2014 not to "
            "alert on, but so Raytrack learns who deployed them, which is what "
            "makes tomorrow's \u201cfirst-ever\u201d and \u201cdormant "
            "deployer\u201d verdicts true rather than guesses.",
        ],
    },
    {
        "version": "2026.09.10.97",
        "headline": "It watches for deployments now, not just for new pools",
        "added": [
            "<b>Raytrack sees a token the moment it is created</b>, before it "
            "has a pool at all. It reads the chain itself for the log a token "
            "emits when it first mints, rather than waiting for somebody to "
            "add liquidity. On a live pass: 217 deployments across five "
            "chains, <b>122 of them with no pool yet</b> \u2014 every one of "
            "which the old feed could not have seen.",
            "This works on <b>Ethereum, Base and Robinhood</b>. It does not "
            "work on BNB (no free node will answer the query) or Solana (its "
            "token program emits over a hundred transactions a second). Those "
            "two keep the pool feed and the health page says so by name, "
            "rather than looking quiet.",
            "<b>A rich, dormant deployer now beats a big pool</b> for the "
            "bot's attention. Candidates are ranked on who is deploying \u2014 "
            "wealth, how long since they last deployed, how their previous "
            "launches went, money that arrived minutes before \u2014 with "
            "liquidity capped at a sixth of the score. A whale waking up to "
            "launch something small scores 100; an unknown wallet on a $2M "
            "pool scores 25.",
            "<b>Nothing is thrown away for being busy any more.</b> A "
            "deployment that misses the enrichment budget waits in a queue and "
            "is re-ranked next pass instead of being dropped. A provider "
            "failing marks it to retry rather than losing it.",
            "<b>The deployer is four things, and they are kept apart</b> \u2014 "
            "who sent the transaction, who the explorer says created the "
            "contract, the factory between them, and which one we are calling "
            "the actor. On factory launches the first two are different "
            "addresses; both are now shown instead of one being discarded.",
        ],
        "fixed": [
            "<b>With deployment alerts switched off everywhere, Raytrack was "
            "recording no deployments at all.</b> The collector was gated on "
            "somebody listening \u2014 in two places \u2014 so the permanent "
            "record grew a hole for every hour nobody had it on, and that "
            "record is what every later \u201cfirst-ever\u201d and "
            "\u201cdormant deployer\u201d verdict is built from. It cannot be "
            "rebuilt after the fact. Collection is always on now; only the "
            "alert is yours to switch.",
            "A pool created ten minutes after a token could overwrite the "
            "deployment time with the POOL's time, so a launch was dated by "
            "when somebody added liquidity to it.",
            "A second sighting of an already-examined token reset it to "
            "unexamined \u2014 paying to analyse it twice and letting it alert "
            "twice.",
        ],
    },
    {
        "version": "2026.09.10.96",
        "headline": "Deployment intel explains itself",
        "added": [
            "<b>/help has a Deployments page.</b> What sets off an alert, what "
            "gets filtered out, what the numbers on the card mean, and what it "
            "cannot do — including that two chains can show you a launch and "
            "nothing about the wallet behind it.",
            "<b>Every switch in /deployintel now says what it does</b>, on the "
            "screen you change it from rather than a help page away.",
        ],
        "changed": [
            "<b>Rich-funded early buy is marked ⏳ instead of ticked.</b> It "
            "was listed as an ordinary checkbox, but nothing feeds it yet, so "
            "turning it on did nothing. It now says so and refuses the tap — "
            "a switch that quietly does nothing is worse than one that admits "
            "it is not built.",
        ],
    },
    {
        "version": "2026.09.10.95",
        "headline": "Raytrack now watches all five chains for new deployments",
        "added": [
            "<b>Deployment intelligence.</b> Every supported chain is watched "
            "for new launches, the wallet that deployed each one is identified, "
            "and a card goes out when a wealthy, dormant or freshly funded "
            "wallet is behind it. <code>/deployintel</code> opens the settings "
            "— it ships OFF and sends nothing until you turn it on.",
            "<b>Copy buttons that actually copy.</b> The deployment card puts "
            "the full contract, deployer and funder addresses on tap-to-copy "
            "buttons — the whole address, not the shortened form on the card.",
            "<b>A Deployment intel page</b> on the dashboard: what fired, "
            "everything detected, what was dismissed and why, and the wallets "
            "deploying repeatedly. Downloads as TXT, CSV or JSON.",
        ],
        "notes": [
            "Deployers are resolved from the chain itself rather than from an "
            "explorer, which is why this works on BNB and Robinhood — neither "
            "has an explorer at all. Those two can show you a deployment and "
            "cannot tell you anything about the wallet behind it, and the card "
            "says so instead of printing zeroes.",
            "Detection is a new-pool feed, so a token launched with no pool is "
            "not seen. Every row records where it came from rather than "
            "implying it saw every contract ever created.",
        ],
        "known": [
            "Roughly 55,000 pools a day appear on Solana alone, and only the "
            "deepest handful per minute can be enriched — the budget goes to "
            "the biggest pools first.",
        ],
    },
    {
        "version": "2026.09.09.94",
        "headline": "A big buy can no longer be crowded out by small ones",
        "fixed": [
            "<b>A dormant wallet put $2.26k into PURR and no alert arrived.</b> "
            "PURR was watched and the buy was nine times the size floor, but "
            "each token only enriches so many first-time buyers an hour and "
            "smaller buys had already spent it — so the one worth seeing was "
            "dropped, with nothing logged and nothing on the health page. "
            "Part of that budget is now reserved for buys big enough to be "
            "worth it, and skips are counted and reported. Same number of "
            "lookups per hour; spent on better buys.",
        ],
        "notes": [
            "Several parts of the bot asking for the same token's market data "
            "at the same moment now share one lookup instead of making one "
            "each — eight became one, measured.",
        ],
    },
    {
        "version": "2026.09.09.93",
        "headline": "The dashboard stops asking the database the same thing twice",
        "fixed": [
            "The <b>Wallets</b> page ran one extra database query per wallet "
            "it showed, against a table it had already read in the same "
            "statement. A page of fifty wallets cost fifty-one reads; it now "
            "costs one, whatever the page size.",
            "The <b>Database</b> page counted every table with its own "
            "separate query — 76 round trips per load. It is 3 now, with the "
            "same numbers.",
        ],
        "notes": [
            "Nothing about alerts, scoring or intelligence changed. These are "
            "the same answers, fetched once instead of repeatedly.",
        ],
    },
    {
        "version": "2026.09.09.92",
        "headline": "Wallet Discovery: paste a contract, get the wallets worth watching",
        "added": [
            "<b>A new Discovery page on the dashboard.</b> Paste a token "
            "contract, pick a chain, and it finds the wallets holding it, "
            "removes the exchanges, pools, bots and market makers, then ranks "
            "what is left by whether they get in early <i>and</i> actually "
            "make money.",
            "Every excluded wallet is shown with the reason it was excluded — "
            "nothing is hidden, and the biggest holders are usually the first "
            "to go, because a pool is not a trader.",
            "Each top wallet carries a <b>why this one</b> panel: win rate, "
            "median outcome, how many separate tokens, how early. The best "
            "single trade is shown and deliberately <i>not</i> counted, so "
            "one lucky call cannot carry a wallet.",
            "Every run is kept. Analyse the same contract next month and you "
            "can see how a wallet's rank moved.",
        ],
        "known": [
            "Telegram is unchanged — this is web only, on purpose.",
            "BNB Chain and Robinhood Chain say so rather than returning an "
            "empty list: neither can supply wallet history without a paid key, "
            "so there would be nothing to judge.",
            "Profitability is currently measured as how the <i>tokens</i> "
            "moved after a wallet bought, not what the wallet realised — no "
            "sell is recorded yet, so realised PnL reads as unknown rather "
            "than as zero.",
        ],
    },
    {
        "version": "2026.09.09.91",
        "headline": "Cards that name the token, and addresses you can paste",
        "added": [],
        "fixed": [
            "<b>A tracking card now says which token it is about.</b> A "
            "subscription saved before the symbol was known printed "
            "“token — tracking update” and never named the "
            "thing. It leads with the symbol now, carries the contract "
            "address either way, and subscriptions already running fix "
            "themselves rather than only new ones.",
            "<b>Wallet addresses on those cards can be copied.</b> They were "
            "the shortened form inside a copy block — so tapping one gave "
            "you <code>GSa2Uw…BpWU</code>, which pastes into no explorer, "
            "no scanner, and not back into this bot. Full addresses now, on "
            "their own line, the way every other card here already did it. "
            "Same fix on the related-wallet rows.",
        ],
    },
    {
        "version": "2026.09.09.90",
        "headline": "Dormant wallets on the web, and an honest account of what we hold",
        "added": [
            "A <b>Dormant wallets</b> page and download \u2014 the "
            "<code>/dormantlist</code> question asked of the whole permanent "
            "record instead of one room's live watch. It keeps answering after "
            "the token is unwatched, which is usually exactly when you want "
            "the file. TXT, CSV and JSON.",
            "Every dormant row carries the evidence it was judged on: the "
            "current gap, <b>the wallet's own median and longest gap</b>, the "
            "ratio between them, and how many trades happened during the "
            "supposed quiet period. A 90-day pause by a wallet that always "
            "pauses 80 days is listed and is <i>not</i> verified; a 17-day "
            "pause by one that usually pauses two days is.",
            "A wallet that kept trading through its gap is <b>shown with the "
            "contradiction on the row</b> rather than quietly dropped. "
            "\u201cWe checked and it was not dormant\u201d is a finding; a "
            "missing row is not.",
            "A <b>Data coverage</b> page that says which tables are filled, by "
            "what, and what each gap costs. Every dash on the wallet pages now "
            "has a reason you can read in one click instead of guessing "
            "whether it is a bug.",
            "Per-wallet coverage on the dossier \u2014 history, trades, "
            "positions, funding, relationships, first activity \u2014 instead "
            "of the single word <i>thin</i>, which meant six different things.",
            "The Wallets page becomes a workspace: a summary strip, six "
            "ranking blocks, more filters, and a <b>Compact / Normal / Dense</b> "
            "control that changes which columns you get rather than only the "
            "font size.",
            "<b>Connections finally have a source.</b> Wallets that keep "
            "arriving together on quiet tokens within hours are linked \u2014 "
            "with hard guards so a busy launch relates nobody, and never above "
            "\u201clikely\u201d, because co-occurrence is not ownership.",
        ],
        "fixed": [
            "A dormancy row could print <b>\u201cUNKNOWN \u00b7 VERIFIED\u201d "
            "on one line</b>, contradicting itself, when the stored verdict "
            "predated the column. The word now comes from the same band that "
            "produced the number.",
            "<b>Running the test suite could spend provider credits.</b> Three "
            "manual scripts were being collected as tests, read the API key at "
            "import and made live calls. They are excluded by name, the key is "
            "read only when they are run deliberately, and any outbound call "
            "during a test now fails loudly instead of quietly billing.",
        ],
    },
    {
        "version": "2026.09.09.89",
        "headline": "The dashboard is now a wallet intelligence terminal",
        "added": [
            "A <b>wallet dossier</b> instead of a table. Three numbers side by "
            "side, because they answer three different questions and none of "
            "them substitutes for another: how good a trader this looks like, "
            "how much it has been worth to <i>us</i>, and \u2014 new \u2014 "
            "<b>how much any of that should be believed</b>. A superb trader "
            "seen twice scores low on the third, and that is a statement about "
            "our file, not about the trader.",
            "<b>Performance over 30d / 90d / 6m / 1y</b>, with the sample size "
            "beside every rate. A window filters when the <i>signal</i> "
            "happened, never when it was measured \u2014 the other way round "
            "quietly keeps the signals that resolved fast and drops the ones "
            "whose outcome arrived late.",
            "<b>Profit capture</b>: what the token did against what the wallet "
            "actually took. A peak of +292% and an exit at -16% is a different "
            "wallet from one that captured 76%, and paper profit reads the "
            "same as realised until somebody measures it.",
            "<b>Eleven rankings</b> \u2014 profit takers, most consistent, "
            "early buyers, 2x/5x/10x rates, DCA, dormant re-entries, fresh, "
            "smart money \u2014 each printing the minimum sample it enforced. "
            "The floor is in the query, so a wallet below it is not ranked and "
            "then hidden; it never enters the ordering at all.",
            "<b>Bots are hidden by default</b> and never deleted, with a "
            "toggle. A wallet with no automation score is still shown: "
            "unscored is not the same as clean.",
            "<b>Track a wallet</b>, configured from its own page and checked by "
            "the same worker that checks tokens \u2014 same intervals, same "
            "scheduler, real Telegram cards. It reads rows the bot already "
            "holds, so it costs nothing to run, and the panel says plainly "
            "what that means it cannot see.",
            "A <b>candidate queue</b> that shows the evidence AND the blockers "
            "on every row, and a toggle for everything it considered. A queue "
            "you cannot disagree with is a queue nobody reviews.",
            "An <b>alpha feed</b> of only the events worth interrupting for, "
            "with the bar printed at the top, and <b>wallet comparison</b> for "
            "two to five wallets \u2014 laid out rather than scored, because "
            "the axes disagree on purpose.",
            "<b>Exports everywhere</b>: one token, one wallet, or the whole "
            "filtered database, in readable text, CSV or JSON.",
        ],
        "fixed": [
            "The discovery score was computed by a function <b>nothing ever "
            "called</b>. The column stayed empty, the leaderboard sorted on "
            "nothing and the candidate queue could never have filled \u2014 a "
            "feature that existed, was tested, and never ran.",
            "Exporting the wallet database fetched one page and then filtered "
            "it, so the screen could say 5,000 matched while the file held "
            "three. The list and the download now take the same filters "
            "through the same query; a test checks eight combinations agree.",
            "A wallet's own page read its behaviour scores from a different "
            "place than the list did, so the same wallet could show 77 on one "
            "screen and \u201cnot judged\u201d on the next.",
            "Scan ids and scanned contracts were the one thing the search box "
            "could not resolve. It returned nothing, which reads as "
            "\u201cno such scan\u201d rather than \u201cnobody looked\u201d.",
        ],
    },
    {
        "version": "2026.09.09.88",
        "headline": "Wallets discovered are now kept forever",
        "added": [
            "Every wallet an alert names is now written to a <b>permanent "
            "record</b> \u2014 what it did, on which token, what the bot thought "
            "of it at the time, and why. Scans add theirs too, but only the "
            "holders the scanner actually flagged.",
            "<b>Unwatching a token no longer forgets what it taught you.</b> "
            "The watch ends; the wallets, their history, their alerts and "
            "their performance all stay. That is the point of the record and "
            "there is a test that deletes the watch outright to prove it.",
            "A <b>Discovery Value</b> per wallet: not how good a trader it "
            "looks like, but how much it has been worth to <i>us</i>. A wallet "
            "that was right once on one token scores below one that has been "
            "right repeatedly across many \u2014 measured, 49.6 against 87.2.",
            "A candidate queue that <b>suggests</b> wallets worth promoting, "
            "with the evidence and the blockers on every row. Nothing is "
            "promoted automatically; the system recommends and you approve.",
            "<b>Wallet exports</b> in three formats \u2014 readable text, CSV and "
            "JSON \u2014 for one token or for the whole database, filtered. A "
            "field the bot never read says <i>unknown</i> rather than 0.",
        ],
        "fixed": [
            "Every scan since the line was written has silently failed to "
            "record its holder count, and thrown away the token snapshot that "
            "followed it \u2014 a read of the wrong field, raising inside a "
            "guard that swallowed it. Found by putting a real scan result "
            "through the recorder rather than a fixture.",
        ],
    },
    {
        "version": "2026.09.09.87",
        "headline": "The last of the old automatic follow-ups are cleared",
        "changed": [
            "Seven follow-ups were still queued from before tracking existed — "
            "each one due to interrupt a room that never asked for it. They "
            "are closed. Nothing was deleted: the rows stay on record, marked "
            "as stopped rather than failed.",
            "Follow-ups are now checked against tracking at the moment they "
            "would <i>send</i>, not only when they are created. So turning "
            "tracking off stops whatever was already queued, instead of "
            "letting it arrive after you asked the bot to stop.",
        ],
        "notes": [
            "Follow-ups for tokens you <i>do</i> track are unaffected and "
            "keep arriving.",
        ],
    },
    {
        "version": "2026.09.09.86",
        "headline": "Every watched token has its own set-alerts button again",
        "fixed": [
            "<code>/watchlist</code> showed a <b>set alerts</b> button for "
            "only the first eight tokens, so a room watching nine or ten had "
            "rows it could see and could not open — reported on ASTEROID. "
            "Every row has one now, up to the ten a watchlist can hold.",
        ],
    },
    {
        "version": "2026.09.09.85",
        "headline": "Alerts stop replying to themselves — tracking is yours to switch on",
        "changed": [
            "<b>An alert is now a signal, not a subscription.</b> Dormant, "
            "Freshie, Whale, DCA, buy, sell and cluster alerts all still fire "
            "exactly as they did, and each one arrives <i>once</i>. The "
            "automatic 5m / 15m / 30m / 1h / 6h / 24h replies are gone.",
            "<b>🔔 Track this token</b> now sits under every alert and beside "
            "every row in <code>/watchlist</code>. Tap it to choose how long "
            "to track for, how often to check, which events matter and at what "
            "thresholds. Nothing recurring starts until you press Save.",
            "Watching and tracking are separate. Watching is “tell me when a "
            "wallet trips a signal here”; tracking is “keep checking and tell "
            "me what happens after”. A token can be watched with tracking off "
            "— and that is the default.",
            "A tracking check that finds nothing <b>sends nothing</b>. No "
            "“still holding”, no “token is +3%”.",
        ],
        "notes": [
            "Provider calls per alert are down from six to two, and those two "
            "exist only to keep the performance history gradeable. A "
            "subscription watching wallet events costs <b>zero</b> lookups "
            "for its whole life; even the fastest one the form allows is "
            "capped at 48 a day.",
            "Every follow-up already recorded is still there, and the "
            "dashboard timelines are unchanged — checkpoints are still "
            "observed for every alert. Only the interruption needs asking for.",
            "Tracking expires by itself and stops checking the moment it does.",
        ],
    },
    {
        "version": "2026.09.08.84",
        "headline": "A follow-up can no longer be hidden by an odd status",
        "fixed": [
            "A follow-up row that ended up with an unexpected status was "
            "neither retried nor counted — it could never be sent and never "
            "showed as outstanding. Anything unfinished now counts as "
            "outstanding whatever its status, and gets sent rather than "
            "quietly dropped.",
            "The pending count and the health page disagreed about rows with "
            "no status set. They use one definition now.",
        ],
        "notes": [
            "Nothing changes for follow-ups already delivered, and no "
            "message is re-sent — verified against the live data before "
            "shipping.",
        ],
    },
    {
        "version": "2026.09.08.83",
        "headline": "Follow-ups can no longer be silently lost",
        "fixed": [
            "<b>A follow-up that failed to send was marked complete and never "
            "retried.</b> The worker closed every one in a <code>finally</code> "
            "block, so a Telegram timeout ended it — and because a Telegram "
            "refusal <i>returns</i> an error rather than raising one, a "
            "refused update vanished with no log line at all.",
        ],
        "added": [
            "A real delivery lifecycle: <b>pending → sending → sent</b>, or "
            "retrying with backoff (5 attempts over ~an hour), or a terminal "
            "<b>failed</b>. Undeliverable errors — chat gone, bot blocked — "
            "are not retried at all.",
            "Claims are atomic, so two workers cannot send the same update "
            "twice, and anything a killed process left in flight is recovered "
            "on the next pass rather than being stranded forever.",
            "<b>/health</b> now counts failed and pending follow-ups and how "
            "long since the worker last ran — a lost update is visible instead "
            "of indistinguishable from a delivered one. Historical ones are "
            "reported separately from those still open.",
        ],
        "notes": [
            "A position now says which history it was built from: the full "
            "on-chain walk, only what the bot recorded, or only this session. "
            "Three parts of the codebase answered that question differently "
            "and one of them resets on every restart.",
        ],
    },
    {
        "version": "2026.09.08.81",
        "headline": "A top-up now says what it did to the position",
        "fixed": [
            "The DCA card was four lines — <i>“Topped up $723, 6 buys, now 7 "
            "in total”</i>. Every number was true and none answered the "
            "question, which is whether somebody is <b>building a position or "
            "fidgeting</b>. Six buys and no sells is accumulation; six buys "
            "and five sells is a wallet trading, and a card that only counts "
            "prints the same 6 for both.",
            "Top-ups held back during a wallet's quiet window were rendered "
            "with <b>no intelligence at all</b> — the same event came out "
            "scored on one path and bare on the other. Both paths now go "
            "through the same enrichment, and the held-back ones are recorded "
            "like any other alert.",
        ],
        "added": [
            "<b>CONVICTION x/100</b> as its own score, from the size of the "
            "add against the position, the buy/sell pattern, the price "
            "context and how much of the wallet it commits.",
            "The add is named for what it is: <b>NEW POSITION</b>, <b>LIGHT "
            "TOP-UP</b>, <b>DCA / ADD</b>, <b>HEAVY ACCUMULATION</b>, "
            "<b>AVERAGING DOWN</b>, <b>AVERAGING UP</b> or <b>RE-ENTRY</b>.",
            "<b>THE ADD</b> — previous position, new position, and the change "
            "— plus position behaviour, the position's own ROI, and every "
            "buy in the position so the shape of the accumulation is visible.",
            "Sells are analysed the same way: what share was sold, what "
            "remains, whether it was the first reduction, and whether it was "
            "a full exit.",
        ],
        "notes": [
            "A $100 add onto a $10k position cannot inherit high conviction "
            "from the four purchases before it — a trivial add is capped, "
            "however committed the wallet has been.",
            "A first position gets no conviction score at all: there is no "
            "accumulation pattern to measure yet, and a low number would read "
            "as a verdict on a wallet that just arrived.",
            "It costs no extra API call — every figure comes from the "
            "position read the card already made.",
        ],
    },
    {
        "version": "2026.09.08.80",
        "headline": "Wallet connections, and a scan-history page",
        "added": [
            "Strong alerts now carry a <b>🔗 CONNECTIONS</b> section: other "
            "wallets this one is linked to, why, and how confident that is.",
            "New wallets get a <b>NEW WALLET x/100</b> reading built from "
            "where the money came from and how much of it — because "
            "<i>“created recently”</i> is not a signal on its own.",
        ],
        "notes": [
            "<b>Sharing an exchange is not a connection.</b> A → Binance → B "
            "is sharing a bank, not a relationship, and a graph that counted "
            "it would connect the whole chain to itself. Exchange funding is "
            "excluded, and so is any funder that has paid more than 200 "
            "addresses — an unlisted hot wallet is still a hot wallet.",
            "One shared token is a popular token, not a relationship. "
            "<i>Strong</i> requires two independent kinds of evidence, so "
            "repeated co-buying alone tops out at <i>likely</i>.",
            "Common ownership is never claimed. The levels stop at strong.",
            "Relationship analysis only runs on alerts that earn it: an "
            "ordinary alert costs 3 database reads, an escalated one 12.",
            "The dashboard has a <b>scan history</b> page — click any row in "
            "the scan log to see what changed since that room's previous scan "
            "of the same token — and alert pages now show the dormancy "
            "verdict with the gap statistics behind it.",
        ],
    },
    {
        "version": "2026.09.08.78",
        "headline": "A dormant alert now means the wallet actually stopped",
        "fixed": [
            "<b>The dormant false positive.</b> A wallet that trades every "
            "nine days, going quiet for eleven, was announced as <b>DORMANT</b>. "
            "Eleven days is its Tuesday. A fixed seven-day threshold cannot "
            "tell a wallet that <i>stopped</i> from a wallet that is "
            "<i>slow</i> — so the bot now compares the gap against that "
            "wallet's own history.",
        ],
        "added": [
            "<b>DORMANCY x/100</b> with its own verdict — VERIFIED, PROBABLE, "
            "WEAK or CONTRADICTED — shown separately from the signal score, "
            "because a card can carry a strong signal and a weak dormancy and "
            "one number cannot say that.",
            "An <b>ACTIVITY</b> block: the current gap, the wallet's typical "
            "gap, its longest ever, and how many days it was active in 90. "
            "These are what make a dormancy claim checkable instead of just "
            "asserted.",
            "When the evidence does not support it, the headline says what "
            "does — <b>RE-ENTRY</b>, <b>INFREQUENT TRADER</b> or <b>ACTIVE "
            "ROTATOR</b> — rather than DORMANT.",
        ],
        "notes": [
            "The alert still fires either way. Detection is unchanged; only "
            "the name and the score change, so nothing is silently lost.",
            "Trading during the supposed quiet period disqualifies dormancy "
            "outright. Transfers alone do not — moving SOL is not trading.",
            "A history that could not be read is reported as unverified, "
            "never as “no activity”. Those are different sentences.",
            "It costs no extra API call: the transaction history it compares "
            "was already fetched to measure the gap in the first place.",
        ],
    },
    {
        "version": "2026.09.08.77",
        "headline": "The dashboard is a console you can drill into",
        "added": [
            "<b>Click anything.</b> A token, a wallet, an alert, a user and a "
            "scan all open a real page now. An alert page shows the exact "
            "scores it fired with, why, and what happened after — market "
            "outcome and wallet behaviour kept apart.",
            "<b>Auto-refresh</b> with pause, resume, speed and refresh-now, "
            "and every panel says whether it is live, stale, empty or failed. "
            "A failed refresh keeps the last good reading and marks it STALE "
            "rather than showing dashes or zeros.",
            "A <b>search box</b> that resolves a contract, wallet, tx hash, "
            "@username or alert id to the right page.",
            "New <b>Performance</b> page measuring whether a high Signal "
            "Score actually did better, and an <b>Intelligence</b> page that "
            "says which rankings cannot be produced yet and why.",
            "A live <b>Watchboard</b> with countdowns, and an Activity feed.",
        ],
        "notes": [
            "Charts are drawn by hand in SVG — no charting library, no extra "
            "download, and a gap in the data renders as a gap rather than a "
            "line drawn through it.",
        ],
    },
    {
        "version": "2026.09.08.76",
        "headline": "Follow-ups say what the wallet did, and scans say what changed",
        "added": [
            "After an alert, the bot now checks at 5m, 15m, 30m, 1h, 6h and "
            "24h whether the <b>wallet</b> added, sold or exited — and messages "
            "you only when something actually changed. <i>“Token +23%”</i> is a "
            "fact you can read off a chart; <i>“sold 93% of what it held while "
            "the token was +172%”</i> is not.",
            "Every alert now carries <b>the wallet's last 5 signals</b>, with "
            "the score it was given at the time next to what happened after.",
            "An <b>OUTCOME</b> view keeps the market result and the wallet's "
            "own behaviour apart — a call that went +200% while the buyer sold "
            "at +12% was not a good call for whoever followed it.",
        ],
        "fixed": [
            "Running <b>/scan</b> twice gave you two cards that looked "
            "identical with different numbers. The second one now has a "
            "<b>SINCE YOUR LAST SCAN</b> section: who arrived, who left, who "
            "doubled down, who sold, who crossed into whale size, whose score "
            "moved.",
        ],
        "notes": [
            "Scan history is per chat. Another room scanning the same token "
            "does not change what your room is told.",
            "A difference is not a change: a position has to move both 25% "
            "and $25 to be listed, and two scans under a minute apart are "
            "treated as one. The token's own move leads the section, so a "
            "position that grew with the price is not read as a decision.",
            "On Base and Ethereum the bot watches buys, so no further "
            "activity is reported as <i>not seen</i> rather than as still "
            "holding — it did not look.",
        ],
    },
    {
        "version": "2026.09.08.75",
        "headline": "Alerts now say how significant the buy actually is",
        "added": [
            "Every alert carries a <b>SIGNAL SCORE</b> out of 100, with the "
            "band and the confidence beside it, and the reasons that produced "
            "it underneath. It leads the card rather than sitting at the "
            "bottom.",
            "<b>BUY SIGNIFICANCE</b> compares the buy to the token's market "
            "cap, its liquidity, its 24h volume and the wallet's own holdings "
            "— the division the card used to leave to you. $500 against a "
            "$50k cap and $500 against $10M are no longer the same sentence.",
            "<b>WALLET INTELLIGENCE</b> prints the scores that exist and says, "
            "in words, which ones there was not enough history to compute. A "
            "wallet nobody could score reads as unjudged, never as zero.",
            "A win rate is withheld under 8 closed priced positions, and the "
            "card says so and says how many are needed.",
            "Conviction clusters score every wallet, report <i>“2 of 3 "
            "scored”</i> rather than dropping the third, and warn when the "
            "wallets are already linked to each other — six wallets that "
            "funded one another are not six opinions.",
        ],
        "fixed": [
            "The trigger price was never stored on any alert: the code read a "
            "key no alert has ever carried. Every performance measurement had "
            "been falling back to market cap while the price sat one field "
            "away.",
            "Wallet scores reached almost no alerts. They were gated to the "
            "higher tiers, and they needed a profile built from the alert "
            "that had not been recorded yet — so a dormant whale holding "
            "$312k produced one line reading <i>“Thin history”</i>.",
        ],
        "notes": [
            "A low score never silences an alert. Dormant, Freshie and Whale "
            "mean exactly what they meant; a weak buy is printed as <i>LOW "
            "SIGNAL</i> next to an alert that still fired.",
            "The Signal Score is an ordering, not a probability. What "
            "happened after each alert is stored separately so the two can be "
            "compared once there is enough history to compare them.",
            "None of it needs an AI key, and none of it costs an extra API "
            "call — it is arithmetic over numbers the alert already had.",
        ],
    },
    {
        "version": "2026.09.08.74",
        "headline": "The admin dashboard actually renders",
        "fixed": [
            "<b>/admin</b> loaded as a blank white page. The bundle asked for "
            "its script and stylesheet at the site root while the bot only "
            "serves them under <code>/admin</code>, so both 404'd — the page "
            "arrived, nothing started, and the tab title looked right the "
            "whole time.",
        ],
    },
    {
        "version": "2026.09.08.73",
        "headline": "The admin token takes effect without a restart",
        "fixed": [
            "<b>ADMIN_API_TOKEN</b> was read once at boot, so setting it "
            "correctly and still seeing <i>“not configured”</i> was possible — "
            "a state where everything looks right and nothing works. It is "
            "read per request now.",
            "An admin page whose database query failed returned a 500. It "
            "degrades to an empty panel with the reason instead — the "
            "dashboard should be most useful when something is already wrong, "
            "not least.",
        ],
    },
    {
        "version": "2026.09.08.72",
        "headline": "The admin dashboard is reachable",
        "added": [
            "The dashboard is now served by the bot itself at "
            "<code>/admin</code>, so it works from a phone rather than only "
            "from a laptop running a dev server. It stays off until "
            "<code>ADMIN_API_TOKEN</code> is set — without it every admin "
            "route answers 503.",
        ],
    },
    {
        "version": "2026.09.08.71",
        "headline": "Ethereum watches can catch up again, and every chain says what it cannot do",
        "fixed": [
            "<b>Ethereum watching could stall permanently.</b> Its public RPC "
            "serves about 96 blocks of logs and the sweep asked for up to "
            "2,000, so roughly thirteen minutes after any hiccup it asked for "
            "a range the node refuses — and because the cursor only moved on "
            "success, it asked for the same refused range every minute after "
            "that until a restart. It now reads in windows the node will "
            "answer and records how far it actually got.",
            "A negative price from a malformed market row was treated as a "
            "real price. It is refused now, like a missing one.",
        ],
        "added": [
            "<b>/admin</b> — an admin dashboard for watches, alerts, signal "
            "performance, wallets, users, scans, API usage and health. It is "
            "off unless a token is configured.",
            "<code>validate_chains.py</code> probes all five chains and "
            "reports what each can actually do today, so a capability claim "
            "with nothing behind it shows up before a card makes it.",
        ],
    },
    {
        "version": "2026.09.08.70",
        "headline": "Wallet intelligence, computed rather than guessed",
        "added": [
            "A deterministic engine that reconstructs <b>trades</b> from what "
            "pools actually recorded, rather than counting token transfers — "
            "one routed purchase is five transfers and one trade, and an "
            "aggregator splitting an order across three pools is still one "
            "decision.",
            "<b>Positions and P&amp;L</b> per wallet and token: average entry "
            "and exit, realised and unrealised, ROI and holding time, with "
            "partial sells handled properly.",
            "<b>Ten independent scores</b> — bot, machine, smart money, "
            "trader, whale, KOL-like, sniper, arbitrage, market maker, "
            "investor — each carrying the evidence that produced it. They are "
            "separate axes on purpose: a wallet can be a bot and profitable, "
            "or large and passive.",
            "A <b>funding graph</b> and conservative wallet relationships, "
            "which refuse to draw a conclusion from a shared exchange funder.",
        ],
        "fixed": [
            "Nothing user-visible changed. This release adds an engine and "
            "wires none of it into the cards yet — the existing dormant, "
            "freshie and whale detection remains exactly as it was.",
        ],
    },
    {
        "version": "2026.09.08.69",
        "headline": "The bot starts remembering what happened after each call",
        "added": [
            "Every alert is now recorded with the market cap it fired at, and "
            "re-measured at <b>5m, 15m, 30m, 1h, 6h and 24h</b>. That makes "
            "<i>which signal actually performs</i> a question with an answer — "
            "it was not one before, because alerts were deleted after a week.",
            "<b>/health</b> gained two sections: the durable store, and what "
            "each data provider is costing in calls, failures and cache hits.",
            "<b>BNB Chain</b> and <b>Robinhood Chain</b> are in the chain "
            "registry. Both can be priced; neither has a free explorer, so "
            "dormant, freshie and whale are <i>not offered</i> there rather "
            "than guessed at, and <code>/scan</code> says so plainly.",
        ],
        "fixed": [
            "Wallet and trading-record caches now survive a redeploy. They "
            "were six-hour in-memory caches on a bot that redeploys on every "
            "push, so the first alerts after each deploy re-paid for wallets "
            "it had read an hour earlier.",
        ],
    },
    {
        "version": "2026.09.08.68",
        "headline": "An explorer having a bad day stops being a verdict on your token",
        "fixed": [
            "<b>/scan</b> on Base answered <i>“That contract does not answer on "
            "Base”</i> for a contract that answers perfectly well. Blockscout’s "
            "whole Base host was down — 503 to every request — and a failed "
            "lookup was being printed as a finding about the token. It now says "
            "the explorer is not answering, which is a different sentence "
            "because it is a different fact.",
            "A token whose contract flags could not be read was told "
            "<i>“Source not published — nobody outside can read what it does”</i>. "
            "That read comes from an endpoint Base refuses about one call in "
            "six, and a failed read was arriving as a No. Unknown is now said "
            "as unknown, and a clean bill is only given where both flags were "
            "actually looked at.",
        ],
        "added": [
            "<b>/health</b> now reports what the Base and Ethereum explorers "
            "have actually been doing, counted from the calls already made. "
            "When Base goes quiet, that is now something you can look up "
            "rather than guess at.",
        ],
    },
    {
        "version": "2026.09.07.67",
        "headline": "/remove and /unwatch stop being confusable in silence",
        "fixed": [
            "<b>/remove</b> on a watched token answered <i>“no longer followed "
            "here”</i> and changed nothing — a success-shaped reply for an "
            "address it had never tracked. It checks the wallet registry "
            "first now, and says what actually happened.",
            "The two commands take the same shaped address and do different "
            "jobs, so the one that cannot help names the one that can: "
            "<b>/remove</b> on a watched token points at <code>/unwatch</code>, "
            "and <b>/unwatch</b> on a tracked wallet points at "
            "<code>/remove</code>.",
        ],
    },
    {
        "version": "2026.09.07.66",
        "headline": "A scan costs a third fewer requests",
        "fixed": [
            "Measured on a live scan: <b>360 requests for 50 holders</b>, and "
            "two of them were a call per wallet for something the API takes a "
            "hundred of per request. Finding who funded each wallet parsed one "
            "transaction at a time, and so did reading each holder's trades.",
            "Both are pooled now — across every holder, and deduplicated, "
            "which matters because wallets that bought in the same bundle "
            "share transactions and those are exactly what a scan is hunting. "
            "That endpoint went from <b>126 calls to 9</b>, and the scan from "
            "<b>360 requests to 254</b>.",
            "Checked for sameness, not just speed: four wallets returned "
            "<b>identical</b> funders through both paths, in one call instead "
            "of four.",
        ],
        "known": [
            "The remaining cost is signature paging and one portfolio read per "
            "holder. Neither batches — both are per-wallet questions the API "
            "only answers one wallet at a time.",
        ],
    },
    {
        "version": "2026.09.07.65",
        "headline": "/scan says what the holders paid",
        "added": [
            "<b>Average entry</b> across the notable holders, on the scan "
            "summary — weighted by what each still holds, so one wallet with "
            "0.02% of the float does not count the same as one with 20%. The "
            "unweighted figure appears beside it when the two disagree, which "
            "is exactly when a single large holder is dragging the average.",
            "With <b>how far the price has moved since</b>, so the line answers "
            "the question it is really being asked: are the people holding this "
            "up or down.",
            "And <b>how many holders it covers</b>, always. An entry price goes "
            "missing for real reasons — no indexed pool, or a buy older than "
            "the roughly 190 days of candles the index keeps — so on some "
            "tokens it is most of the list. <i>“Average entry $711k mc”</i> "
            "over 6 holders of 40 is a different claim from the same words "
            "over 39 of 40. The dominant reason for the missing ones is named.",
            "Where nothing can be priced at all — a token minutes old, with no "
            "candles yet — the block is left out rather than printed as an "
            "average of nothing.",
        ],
    },
    {
        "version": "2026.09.07.64",
        "headline": "Cards no longer die on a value that did not read",
        "fixed": [
            "A deep pass over every card, dropping each field in turn and then "
            "setting each to null. <b>Eleven</b> places would throw rather than "
            "leave a gap — and because a card is built before it is sent, a "
            "throw means the message never changes and the <b>button looks "
            "dead</b>. That is the same failure as the scan pager stopping at "
            "the 8th wallet, and it could have hit the alert card too, where "
            "the cost is a missed alert rather than a blank line.",
            "The reason two of them were reachable: <code>get(key, 0)</code> "
            "returns <b>null</b> when the key exists and is empty — the default "
            "only applies to a missing key. That pattern was also live in the "
            "scan's own classifier and rating, where it would take down a whole "
            "scan rather than one card.",
            "A wallet whose share of supply could not be read no longer prints "
            "<b>0.00% of circulating supply</b>. That is a claim, and zero is "
            "the wrong one — the line is dropped instead.",
            "The Solana wallet report now states its chain, like the Ethereum "
            "and Base ones do. It was relying on the default being Solana, "
            "which was right today and silently wrong the moment a second "
            "chain reached the same card.",
        ],
    },
    {
        "version": "2026.09.07.63",
        "headline": "Buttons that did nothing now either work or say why",
        "fixed": [
            "<b>Paging through a scan's wallets stopped at one of them.</b> "
            "Reported as <i>“after the 8th it won't go further”</i>. The card "
            "is built before it is sent, so one wallet whose data broke the "
            "renderer threw out of the whole button press — logged, and the "
            "message on screen never changed. That wallet now shows a short "
            "note instead, and <b>Next still works past it</b>.",
            "Underneath it, a second silence: a card <b>Telegram refused</b> "
            "was being dropped without a word, because the sender returns "
            "<code>ok: false</code> rather than raising. Refusals are logged "
            "now, and the card is re-sent as plain text so the reader gets "
            "something rather than a dead button.",
        ],
    },
    {
        "version": "2026.09.07.62",
        "headline": "/price got cheaper and its holder count got real",
        "fixed": [
            "<b>/price</b> was paging Helius three times for a holder count "
            "and then reporting it as a floor — <i>“3,000+”</i> — because a "
            "full page means there are more. <b>/holders</b> has been reading "
            "the same number from Jupiter all along: one call, free, exact. So "
            "the two commands were paying different prices for the same fact "
            "and printing different answers for it.",
            "BONK now reads <b>1,013,759 holders</b> instead of “3,000+”, and "
            "the card costs <b>four Helius calls instead of seven</b>. A token "
            "too new for Jupiter still falls back to the old paging.",
        ],
    },
    {
        "version": "2026.09.07.61",
        "headline": "Fewer requests per wallet",
        "fixed": [
            "The <b>ETH price</b> was being fetched once per wallet — a single "
            "number for the whole chain, asked again by the record builder and "
            "again for every holder in a scan. It is shared now, and it also "
            "arrives free inside the balance read, so the extra request is "
            "gone rather than merely shared. A judged buyer went from <b>six "
            "requests to four</b>.",
        ],
    },
    {
        "version": "2026.09.07.60",
        "headline": "Scans on Ethereum and Base can now tell when a holder actually got in",
        "added": [
            "A <b>Blockscout Pro key</b> is used for one call: when a holder "
            "first received the token. On the free explorer that query took "
            "<b>27 to 62 seconds</b> per holder and often had to give up; on "
            "the paid one it is <b>1.4 to 5.8</b>, and it answers.",
            "So a scan labels far more of what it reads. The same Base token "
            "scanned before and after went from <b>22 notable holders to 38</b> "
            "— dormancy and freshness both need an entry point, and holders "
            "whose entry could not be read were silently skipped by both.",
        ],
        "known": [
            "The key is used for that one call and nothing else, which is what "
            "the measurements support. It is <b>not</b> more reliable in "
            "general — over twelve calls the paid host answered 7 where the "
            "free host answered 5 of 5 — and it returns <b>no prices at all</b>, "
            "so every net-worth figure on every card still comes from the free "
            "explorer.",
            "Without a key nothing changes: the free path is still there and "
            "still runs when the paid one refuses.",
            "A scan of a very large token still takes minutes. This bought "
            "completeness rather than speed, and calling it a speed-up would "
            "be wrong — 50 holders in 403s against 43 in 299s.",
        ],
    },
    {
        "version": "2026.09.07.59",
        "headline": "Base stops failing, and an EVM wallet card shows what the wallet is worth",
        "fixed": [
            "<b>Dormant lists would not open.</b> A list of 94 buyers opened "
            "nothing at all and a list of 12 showed 7. Nothing was wrong with "
            "the buttons: every card was cut to Telegram's length limit with a "
            "blind slice, and a cut landing inside a tag makes Telegram reject "
            "the <i>whole</i> message. Measured — twelve dormant rows come to "
            "4,096 characters exactly, one tag short of balanced. Cards drop "
            "whole lines now and say how many they left out.",
            "<b>Base kept failing.</b> Its explorer refuses somewhere between "
            "one call in six and one in two, at random, where Ethereum's "
            "refuses none — measured over six identical calls per endpoint. "
            "One retry was not enough for that; four is, and the refusals come "
            "back in about a second so they cost almost nothing.",
            "<b>A Base /scan could not finish.</b> It read twelve wallets in "
            "four minutes and gave up, while the same scan on Ethereum "
            "finished in 105 seconds. One call was the whole difference: "
            "reading when a holder first got the token cost 18 to 101 seconds "
            "each on Base. It is bounded now, and a Base scan of the chain's "
            "busiest token — 1.2 million holders — finishes in five minutes.",
            "<b>A pasted Ethereum or Base contract did nothing.</b> The paste "
            "handler tested every address against the Solana pattern, so an "
            "<code>0x…</code> address was never recognised at all. Pasting one "
            "now offers to watch it, exactly as a Solana mint does.",
        ],
        "added": [
            "<b>Alert cards on Ethereum and Base show what the wallet is "
            "worth</b> — a real total across its positions, not the "
            "<i>“at least $1.0k — ETH alone”</i> floor. A live card said that "
            "about a wallet holding <b>$9,275</b>. Both sentences were true; "
            "only one of them tells you what you are dealing with.",
            "Which means <b>WHALE</b> can now appear beside <b>DORMANT</b> and "
            "<b>FRESH</b> on those chains. The badge is a claim about money, "
            "so it was never allowed to fire while the money was a floor.",
            "<b>The 30-day track record is on the alert card too</b>, rebuilt "
            "from the chain. It read <i>“the trading record covers Solana "
            "wallets only”</i> on every Ethereum and Base alert.",
        ],
        "known": [
            "A wallet holding only tokens the explorer has no price for now "
            "reads as <b>unknown</b>, naming how many it holds — not as "
            "<i>empty</i>. It was saying empty about a wallet holding six.",
            "Base's explorer still refuses calls at random; the retries hide "
            "most of that, and a scan of a very large token can take five "
            "minutes.",
        ],
    },
    {
        "version": "2026.09.07.58",
        "headline": "Ethereum and Base wallets have a track record now",
        "added": [
            "<b>/walletcheck</b> on Ethereum and Base shows a real <b>track "
            "record</b> — win rate, what it actually took in profit, average "
            "hold, and how its positions ended. Every one of those pages read "
            "<i>“No cross-token record for this wallet”</i> before, because "
            "the service that answers it covers Solana only. This is rebuilt "
            "from the chain itself: a swap moves two tokens in one "
            "transaction, and the side paid in dollars says what the trade was "
            "worth.",
            "When there is no record, the card now says <b>which</b> reason — "
            "nothing sold yet, no swaps in the window, or trades it could not "
            "put a price on. Those are different facts and read differently.",
        ],
        "fixed": [
            "The record page linked to <b>GMGN</b> for Ethereum and Base "
            "wallets, which does not index either.",
            "Every page header began with a stray <b>·</b> on those chains.",
        ],
        "known": [
            "The record covers swaps quoted in a stablecoin or in wrapped ETH. "
            "A token-for-token swap is <b>skipped</b>, not guessed at, and the "
            "count of what was skipped is kept. Trades quoted in ETH are "
            "valued at today's ETH price, so treat those as approximate; "
            "stablecoin trades are exact.",
            "A wallet with more than one page of history does not get a "
            "<i>first seen</i> date — the explorer pages fifty at a time and "
            "the oldest row read is only where it stopped looking, not where "
            "the wallet began.",
        ],
    },
    {
        "version": "2026.09.07.57",
        "headline": "The Base holder read was being cut off by its own stopwatch",
        "fixed": [
            "<b>“Base's explorer would not answer for this token's holders”</b> "
            "kept coming back for tokens that read perfectly well. Timed "
            "against one of them: every successful read took <b>23 to 26 "
            "seconds</b> and the bot gave up at <b>25</b> — so about half the "
            "requests that were working were being killed by our own clock and "
            "reported as the explorer refusing. It waits properly now. Five "
            "runs against the token that kept failing: five successes.",
        ],
        "known": [
            "<b>Its last 30 days</b> — the cross-token trading record on a "
            "wallet card — still covers Solana wallets only, and says so.",
        ],
    },
    {
        "version": "2026.09.07.56",
        "headline": "Entries are priced on every chain, and holdings are listed",
        "added": [
            "Holder cards on <b>Ethereum and Base</b> now show what the token "
            "cost when each wallet walked in — <i>“Entry $23M mc, −62% "
            "since”</i>. They read <i>“Entry not priced”</i> on every row "
            "before, which looked like a failure and was an omission: the "
            "candles cover these chains perfectly well and were being asked "
            "for on Solana's network whatever the token was.",
        ],
        "fixed": [
            "<b>/walletcheck</b> and scan cards listed one holding and <i>“and "
            "7 smaller”</i> for a wallet holding eight. The dust rule is about "
            "the tail and was deciding the whole list — on a $60.7k wallet it "
            "hides anything under $60. You now get the top five at least, on "
            "every chain.",
            "Amounts under a dollar printed as <b>$0</b>. Something is not "
            "nothing, so cents now read as <code>&lt;$1</code> — and holdings "
            "worth nothing are not padded into the list to make up five.",
            "<b>“Base's explorer would not answer for this token's holders”</b> "
            "on a token that reads perfectly well a second later. That endpoint "
            "answered 6 of 8 calls when measured, and the two failures came "
            "back to back — so two attempts was about a one-in-sixteen chance "
            "of calling a readable token unreadable. It now keeps trying while "
            "there is time, and says which page it is on rather than sitting "
            "at 0%.",
            "A token whose details endpoint fails is now read from the address "
            "endpoint instead, which carries the same information.",
        ],
    },
    {
        "version": "2026.09.07.55",
        "headline": "A stuck scan can be stopped, and a scan card stops arguing with itself",
        "added": [
            "When a scan is already running, the reply now carries a "
            "<b>🛑 Cancel it and scan this</b> button — and says what is "
            "running and for how long. <i>“One at a time”</i> was true and had "
            "no way out of itself: a scan wedged on an explorer that would not "
            "answer held the slot until it timed out minutes later. Works the "
            "same on Solana, Ethereum and Base.",
        ],
        "fixed": [
            "A scan card said <b>“Holds — no market price for this token”</b> "
            "and then listed that same token at <b>$846k</b> four lines below. "
            "Both came from one scan and only one could be right.",
            "It was neither, quite. The explorer carries its own price per "
            "token and it is not the market price — for that token it was "
            "<b>4.5× too high</b>, which is what produced the $846k. The token "
            "being scanned is now valued at the market price everywhere on the "
            "card, and the real figure was $189k.",
            "A wallet was told it <b>“holds nothing but this token”</b>, and "
            "docked points for it, when the explorer had simply failed to put "
            "a price on the 2,127 other things it held. Unknown holdings are "
            "not absent holdings.",
            "Holder cards on Ethereum and Base offered <b>“Open in Solscan”</b>.",
            "A scan that hit a refusing explorer sat at 0% without a word. It "
            "now says which page it is reading, says when it is retrying, and "
            "gives up on a clock instead of going quiet for minutes.",
        ],
    },
    {
        "version": "2026.09.07.54",
        "headline": "Two things an alert card was saying that it did not know",
        "fixed": [
            "A card read <b>“Wallet holds at least $0”</b>. True and useless: "
            "the wallet held a fraction of a dollar of gas, which rounds to "
            "zero, so the line claimed money and then showed none. Below a "
            "dollar there is nothing to report, and it now says the worth "
            "could not be read instead of reporting nothing as a number.",
            "A card read <b>“DORMANT added to $ASTEROID”</b> about a wallet "
            "whose history was never checked. <i>Added to</i> says it already "
            "held some — which is simply false for anyone buying for the first "
            "time, and on Ethereum and Base that history is not read at all, "
            "so every alert there said it. It now says <b>bought</b>, which is "
            "true either way, and still says <i>First buy</i> only where that "
            "was actually verified.",
        ],
        "known": [
            "If you saw <i>“market cap unavailable”</i> on an Ethereum alert "
            "before today, that was the price fallback asking the wrong "
            "network — fixed in the last release. The same token now reads "
            "$8.8M.",
        ],
    },
    {
        "version": "2026.09.07.53",
        "headline": "Ethereum alerts were being judged on Base. They are not now",
        "fixed": [
            "An <b>Ethereum</b> buy was judged against <b>Base</b>: Base "
            "history for how long the wallet had been quiet, a Base balance "
            "for what it is worth, and Base explorer links on a card about an "
            "Ethereum transaction. Every number on it looked reasonable. A "
            "wallet silent on Base and busy on Ethereum would have been "
            "announced as a dormant whale waking up.",
            "Worse underneath: a wallet was remembered by its address alone, "
            "so the <i>same</i> address on Ethereum and on Base shared one "
            "record and whichever was read first answered for both. One real "
            "address has <b>18,168,610</b> transactions on Ethereum and "
            "<b>25</b> on Base — so the Base reading would have walked a "
            "bridge wallet straight past the machinery filter and announced an "
            "exchange as somebody who chose to buy. Wallets are now remembered "
            "per chain.",
            "On a Base or Ethereum token, <i>“read the gaps”</i> asked Solana "
            "about the wallets, found nothing, and reported <i>“the chain no "
            "longer shows a gap”</i>. The chain shows it perfectly well — the "
            "wrong one was asked, and the answer was printed as a finding.",
            "The third price index was asked about Base for every Ethereum "
            "token, so it answered nothing — which reads exactly like a token "
            "nobody lists. It is the index that covers for the other two being "
            "rate-limited, so this only ever showed up at the worst moment.",
            "A brand-new token could not be found at all: the chain lookup "
            "treated <i>“this chain knows it but reports no holders yet”</i> "
            "as <i>“never heard of it”</i>, which is exactly the shape of a "
            "token deployed an hour ago.",
            "A scan on Ethereum or Base can now name the wallet that "
            "<b>deployed</b> the token, which it never could before.",
        ],
    },
    {
        "version": "2026.09.07.52",
        "headline": "Ethereum and Base do everything Solana does, minus what they cannot",
        "added": [
            "<b>/scan</b> now reads an Ethereum or Base contract. The same "
            "card, the same categories, the same buttons — holder list with "
            "the pools taken out, every holder's age, activity, dormancy and "
            "real priced worth. ASTEROID on Ethereum: ten wallets read in "
            "twenty-five seconds, where a Solana scan takes minutes.",
            "<b>/walletcheck</b> takes an <code>0x</code> wallet. Because the "
            "same address is live on <i>every</i> EVM chain holding different "
            "things, it asks which one you meant rather than guessing — a card "
            "headed with the right address and filled with the wrong chain's "
            "balances is worse than a question, because nothing on it looks "
            "wrong.",
        ],
        "fixed": [
            "<b>/holders</b> on an <code>0x</code> contract could answer <i>“I "
            "could not read a holder count”</i> for a token with tens of "
            "thousands of them. It was working out which chain the token was "
            "on by asking a <i>price</i> index, and when that index was rate-"
            "limiting the bot the whole command gave up — over a number that "
            "needs no price at all. It now asks the explorers directly when "
            "the index stays quiet.",
            "A wallet card for an Ethereum or Base address offered <b>“Open in "
            "Solscan”</b>, which has never heard of it.",
            "A scan on those chains no longer prints <i>“no wallets matched "
            "the insider or bundle flags”</i>. Both checks are measured in "
            "Solana slots and cannot run there — so the card now says they did "
            "not run. A green tick nobody earned is worse than no tick.",
            "Where a wallet holds more history than can be read back, the scan "
            "says how many and claims no entry point or dormancy for those, "
            "instead of dating them to whenever it stopped looking.",
        ],
        "known": [
            "<b>Continuous wallet tracking</b> — the 84 wallets the bot "
            "follows on its own — is still Solana only. Watching a token, and "
            "every command above, works on all three chains.",
            "A scan on Ethereum or Base runs <b>fewer checks</b>: no sniper, "
            "no bundle, no insider. All three are slot-based and those chains "
            "have no slots. The card names them rather than leaving you to "
            "assume they passed.",
            "<b>BNB is still not supported</b> and is not a setting away.",
        ],
    },
    {
        "version": "2026.09.07.51",
        "headline": "/price and /holders answer for Ethereum and Base",
        "added": [
            "<b>/price</b> takes an Ethereum or Base contract now. Everything "
            "the Solana card shows: cap and the day's move, liquidity against "
            "cap, volume, the hour's buys against its sells, the holder count "
            "and what the top ten hold — and the chart with it. PEPE answers "
            "in about two seconds.",
            "<b>/holders</b> takes one too. The count is <i>exact</i> on these "
            "chains rather than the “4,000+” floor Solana reports, because it "
            "arrives with the token itself instead of having to be counted.",
        ],
        "fixed": [
            "An Ethereum or Base token is no longer told its <b>mint and "
            "freeze authority are revoked</b>. Those are Solana things, and a "
            "token with neither was quietly collecting the padlock that says "
            "both were given up — a reassurance nobody earned, on a chain "
            "where a contract can still be allowed to print more. Those cards "
            "now report what can actually be checked there: whether the code "
            "is published, and whether it can be swapped out underneath you.",
            "Liquidity pools are no longer counted as holders on those chains. "
            "The biggest holder of nearly every token is its own pool, so the "
            "concentration line was describing the exchange rather than "
            "anybody holding it — BRETT's real figure is 28% across the top "
            "ten, with a further 5% sitting in pools and now said separately.",
            "A holder list the explorer refuses to return now says so. It came "
            "back empty before, which reads as <i>“no holders found”</i> — "
            "about a token with 948,041 of them.",
        ],
        "known": [
            "<code>/scan</code> and <code>/walletcheck</code> are still "
            "Solana-only.",
            "<b>/holders</b> on Ethereum and Base shows the count with no "
            "movement lines yet. Nothing free keeps that history for those "
            "chains, so the bot starts recording it the first time anyone "
            "asks — ask twice a day apart and the second one can answer.",
        ],
    },
    {
        "version": "2026.09.07.50",
        "headline": "Ethereum tokens can be watched, and a chain is now a row",
        "added": [
            "<b>/watch</b> now takes an <b>Ethereum</b> contract as well as a "
            "Solana or Base one. The same three signals, the same alert card, "
            "the same wording — Ethereum was added as a row in a table rather "
            "than as a third copy of the code, which is why it arrives with "
            "the fixes the other two already had instead of repeating their "
            "bugs.",
        ],
        "fixed": [
            "A token's chain is now read from the price index that already "
            "answered about it, not guessed from its address. An address "
            "beginning <code>0x</code> is valid on Ethereum and Base at the "
            "same time and says nothing about which one it trades on — so "
            "every Ethereum token would have been filed as a Base watch, and "
            "a Base watch reading Base for a pool that is not there reports, "
            "truthfully and forever, that nobody is buying.",
            "A token on a chain this bot does not read is now refused by "
            "name, rather than quietly filed under the default and watched "
            "somewhere it does not exist.",
            "Every link on an alert card comes from one table shared with the "
            "rest of the bot, so a new chain cannot arrive with the right "
            "numbers and the wrong explorer.",
        ],
        "known": [
            "Ethereum and Base have <b>watch only</b>. <code>/scan</code>, "
            "<code>/price</code>, <code>/holders</code> and "
            "<code>/walletcheck</code> are still Solana-only and say so at "
            "the door.",
            "<b>BNB is not supported</b>, and it is not a setting away: there "
            "is no free index for it, so wallet history, age and worth cannot "
            "be read there at all — which is two of the three things an alert "
            "is for. It was tried and deliberately left out rather than "
            "shipped as a chain that could only ever report silence.",
        ],
    },
    {
        "version": "2026.09.07.49",
        "headline": "The watchlist fills itself in, on one call instead of thirty",
        "fixed": [
            "<b>/watchlist</b> asked every index separately for every row, so a "
            "ten-token list was up to thirty calls against an index that "
            "refuses most of what this bot sends it — fixing yesterday's blank "
            "rows by asking harder, which earns more refusals. DexScreener is "
            "still asked first for each row, so anything it answers matches "
            "that token's own card exactly; every row it refuses is now priced "
            "by <b>one</b> GeckoTerminal call between all of them, and Jupiter "
            "still covers the brand-new tokens neither of the others has yet.",
        ],
    },
    {
        "version": "2026.09.07.48",
        "headline": "Base links go to Base, and the watchlist has its numbers back",
        "fixed": [
            "Every link on a Base alert opened to nothing. The transaction went "
            "to <b>Solscan</b>, which has never heard of it; the chart went to a "
            "DexScreener page under <code>/solana/</code>; the wallet went to "
            "<b>GMGN</b>, which does not cover Base — the same card says so four "
            "lines higher. The numbers on those cards were right the whole time, "
            "so this only ever showed up on a tap. Base cards now open a Base "
            "explorer, the Base pair, and the wallet on that explorer.",
            "<b>/watchlist</b> showed no market cap and no <i>since watched</i> "
            "move on any row — the two numbers the list is opened to read. It "
            "asked DexScreener alone, which rate-limits this bot by IP at "
            "roughly <b>48 refusals in 49 calls</b>, and a refused row renders "
            "exactly like a token with no market: the card was blaming the token "
            "for the index declining. It now falls through to Jupiter and "
            "GeckoTerminal like every other card, and prices Base rows on the "
            "index that actually covers them.",
        ],
    },
    {
        "version": "2026.09.07.47",
        "headline": "A bridge solver is not a whale, and 861 is not 0",
        "fixed": [
            "An alert read <b>WHALE added to $CUBE</b> about an address tagged "
            "<i>Relay: Solver</i> — a bridge filler. Nothing available said "
            "no: it is a plain wallet, not a contract; it holds real money, so "
            "the size test passed; it trades constantly, so there was no "
            "dormancy to rule it out. The one unambiguous thing about it was "
            "that it had sent <b>16,874,608 transactions</b>. Above fifty "
            "thousand a wallet is machinery and gets no alert at all — an "
            "alert is about somebody who <i>chose</i> to buy, and a solver "
            "filling an order did not choose anything.",
            "The same card said <b>0 CUBE</b> for a real $680 buy. CUBE "
            "divides into nine places and no price index says so, so the "
            "amount was divided by a billion too many. Decimals now come from "
            "the token contract, once, and every watch already placed repairs "
            "itself on its next sweep. The dollar figure was right throughout, "
            "which is exactly why it went unnoticed.",
            "The transaction count is now read from the chain before the "
            "explorer is asked for anything. The explorer times out on "
            "precisely the busiest wallets — the ones that most need ruling "
            "out — so reading it afterwards meant a solver could not be "
            "measured at all.",
            "A server error from the explorer is retried once. Each one used "
            "to cost a real answer: no history means no dormancy, which means "
            "a dormant wallet buys and nothing is said.",
        ],
    },
    {
        "version": "2026.09.06.46",
        "headline": "A top-up is a top-up again, not a first buy",
        "fixed": [
            "A card read <b>WHALE added to $ZCAT</b> at the top and "
            "<b>Bought $10.7k</b> in the body, over a position block listing "
            "nine earlier buys. The alert knew which of the two it was — it "
            "says so in the message it hands over — and nothing was reading "
            "that, so <b>every</b> top-up past the quiet window went out "
            "wearing a first-buy card: the wrong verb, the thirty-day record "
            "block repeated for no reason, and the top-up’s own context "
            "(<i>buy 9 of 9</i>) dropped.",
            "Top-ups now read <i>Topped up $10.7k at $94M mc "
            "(▲ 370% since you started watching) — 2 buys, now 9 in "
            "total</i>. The move since <b>your</b> room started watching is on "
            "the short card now as well, which it never was.",
            "One place decides which card a message gets, so the live path and "
            "the sweep that catches held-back top-ups cannot disagree about "
            "the same note.",
        ],
    },
    {
        "version": "2026.09.06.45",
        "headline": "Base watching, checked over and made faster",
        "fixed": [
            "<b>An alert could have named a router as the buyer.</b> A pool log "
            "says who received the tokens, and on Base that is usually "
            "Uniswap’s router — which holds real ETH and trades "
            "constantly, so it reads exactly like a whale. A buy whose real "
            "signer cannot be read is now dropped rather than blamed on "
            "whatever the log named, and ten known routers are refused "
            "outright.",
            "The card’s own market cap, price and liquidity were still "
            "asking one index. With that index refusing 48 calls in 49, an "
            "alert that had been earned could go out with its numbers blank. "
            "It uses the full chain now, same as the watch itself.",
            "<i>Could not read its trading record — the lookup failed</i> on a "
            "Base card. Nothing failed: that record covers Solana. It now says "
            "so instead of inviting a retry that can never work.",
        ],
        "changed": [
            "<b>Every Base pool is now read in one request.</b> Watching thirty "
            "Base tokens costs the same two calls a sweep as watching one.",
            "Judging got <b>4× faster</b> — the two explorer reads run at "
            "once rather than in turn — and buys are judged in parallel "
            "batches with a hard cap, so a slow explorer can no longer hold up "
            "everything else the bot does on its minute.",
            "A sweep that falls behind its window now says so in the log "
            "rather than skipping the blocks in silence.",
        ],
    },
    {
        "version": "2026.09.06.44",
        "headline": "A third index, so one rate limit stops nothing",
        "fixed": [
            "<code>/watch</code> on a Base contract answered <i>the price index "
            "did not answer</i>, three attempts running, for a token that is "
            "listed perfectly well. DexScreener rate-limits by IP and this bot "
            "is one address — <b>48 refusals out of 49 calls</b> in an hour "
            "— and the only fallback behind it knows Solana and nothing "
            "else. Base had nothing behind DexScreener at all.",
            "<b>GeckoTerminal</b> now sits behind both, free and keyless, and "
            "it answers for Solana and Base alike. Solana gains from it too: "
            "its existing fallback was returning nothing <b>fifteen times out "
            "of fifteen</b>, and there was no third thing to ask.",
        ],
    },
    {
        "version": "2026.09.06.43",
        "headline": "/watch now works on Base as well as Solana",
        "added": [
            "Paste a Base contract into <b>/watch</b> and it works. The bot "
            "reads which chain from the address itself — <code>0x</code> and "
            "forty hex digits is not a shape any Solana mint can take — so "
            "there is nothing to configure and nothing to choose.",
            "Same three signals, same rules, same cards: <b>dormant</b>, "
            "<b>fresh</b> and <b>whale</b>, judged by the identical dormancy "
            "walk rather than a second set that could drift from the first.",
            "Two honest differences, both said on the card. Base has no free "
            "push feed, so its pools are <b>read once a minute</b> instead of "
            "streamed — an alert lands within about a minute of the buy "
            "rather than within a second. And a wallet’s worth is a "
            "<b>floor</b> from its ETH balance, not a full portfolio, so a "
            "Base card says <i>holds at least $X — ETH alone</i>.",
            "A Base card also will not claim a first buy. Whether a wallet had "
            "traded the token before is not readable there for free, so it "
            "says what it saw rather than announcing an entry it cannot "
            "verify.",
            "<code>/scan</code>, <code>/price</code> and <code>/holders</code> "
            "stay Solana only — they read indexes that do not cover Base, "
            "and they refuse at the door rather than failing three calls deep.",
        ],
    },
    {
        "version": "2026.09.06.42",
        "headline": "Sleepers show their position; access is revoked from the list",
        "added": [
            "Each row of <b>/dormantlist</b> now says what the wallet got in "
            "at, what its bag is worth today and its cumulative P&amp;L — "
            "<i>in at $53M mc · bag $89.0k · P&amp;L +$21.4k</i>. A wallet that "
            "sold out says so and shows what it took out.",
            "<b>/chats</b> and <b>/dmuser</b> now open by asking which list you "
            "want, groups or direct messages, and every row there carries "
            "<b>🚫 Revoke</b> and <b>⏳ Terminate</b>. Revoke asks first: it is "
            "one tap from Terminate on a phone and it is not a pause — "
            "access, schedule and greeting all go and coming back needs a new "
            "code.",
        ],
        "fixed": [
            "The groups page listed <b>people</b> where the room names should "
            "have been. It showed whoever redeemed the code, so three rows read "
            "as handles and there was no way to tell which room a Revoke button "
            "belonged to.",
            "<b>/chats</b> printed a flat list of ids with nothing to press, "
            "while the help page had been describing the panel with the buttons "
            "for releases. Only the command had drifted.",
        ],
    },
    {
        "version": "2026.09.06.41",
        "headline": "The sleep length is read back on its own",
        "fixed": [
            "<code>/dormantlist</code> came back with twenty seven rows all "
            "reading <i>for how long is no longer on record</i>, which says "
            "nothing about anything. The alert had said it at the time — "
            "<i>silent for 15 days before this</i> — and that sentence went "
            "to the chat and nowhere else.",
            "Opening a token now reads them off the chain by itself — no "
            "button, because the button sat below twelve rows of wallet "
            "addresses, which is a long way to scroll to be told that the "
            "thing you asked for needs asking for again. The card goes up "
            "at once and rewrites itself when the numbers land. Tested against "
            "the wallets from the report: <b>3 months</b>, <b>2 months</b>, "
            "<b>8 days</b>, recovered in five seconds. What it reads is "
            "written down, so it is paid for once and reopening the card "
            "costs nothing.",
            "A wallet the chain has already been read for and had no gap to "
            "give now says <i>the chain no longer shows a gap</i> rather than "
            "sitting in the queue forever. That is an answer, not a blank.",
            "Alerts from now on keep their own sentences, so the list quotes "
            "what the alert said instead of rebuilding a worse version of it "
            "from the parts.",
        ],
    },
    {
        "version": "2026.09.06.40",
        "headline": "/dormantlist — which sleepers woke up for what",
        "added": [
            "<b>/dormantlist</b> opens a card of the tokens this chat is "
            "watching, with the number of dormant buyers on each button — "
            "so you can see which token the sleepers went for without opening "
            "anything.",
            "Pick one and it lists them <b>longest asleep first</b>: how long "
            "each had been silent, what it spent, how many times it has come "
            "back, and whether it was funded shortly before buying. Only "
            "buyers since <b>your</b> chat started watching, not since whoever "
            "watched it first.",
            "The sleep length is now written down when the alert fires. It "
            "never was — the record kept the label and not the number, and "
            "the history it is worked out from falls out of cache within six "
            "hours, so by the time anyone asked, the answer was gone. Older "
            "alerts show as dormant with the length marked as no longer on "
            "record, rather than sorted as though they slept for nothing.",
        ],
    },
    {
        "version": "2026.09.06.39",
        "headline": "Clear a whole watchlist from the card",
        "added": [
            "<code>/watchlist</code> now carries an <b>Unwatch all</b> button "
            "when there is more than one token to stop. Eight watches used to "
            "mean typing <code>/unwatch</code> eight times, which is the kind "
            "of chore nobody does — so watches sat there firing at tokens "
            "no one was trading any more.",
            "It asks first. The button names every token that would go and who "
            "is asking, because in a group anybody can press it and what it "
            "takes away includes each token's starting market cap and alert "
            "count. Second press clears them; <b>Keep them</b> backs out.",
            "It only clears the room you press it in. The same token watched "
            "somewhere else stays that room's watch.",
        ],
    },
    {
        "version": "2026.09.06.38",
        "headline": "A card can no longer say it cannot price money it is showing",
        "fixed": [
            "An alert read <i>Wallet worth could not be priced</i> four lines "
            "above <i>Still holding $57.0k</i> of the very token it was "
            "reporting on. Checked by hand afterwards, the wallet priced in "
            "under a second at <b>$94k</b>. Both lines were true readings of "
            "different sources; together they were nonsense.",
            "Worth is no longer yes-or-no. When the price index refuses, the "
            "card adds up what is definite anyway — the chain's own SOL "
            "balance and the position it is already reporting — and says "
            "<b>holds at least $88.0k — SOL and TOAD alone</b>. "
            "<i>Could not be priced</i> is now printed only when genuinely "
            "nothing is known.",
            "<b>The position panel had never rendered.</b> Its call was "
            "guarded by a variable that, fifty lines above where it is set, is "
            "always empty on that path — so every first-alert card had been "
            "silently missing <i>ITS POSITION</i> since the panel was written. "
            "Nothing errored; the block just came out blank.",
            "A rate-limited lookup could overwrite a good price already in the "
            "cache, so the next card reported a wallet as unpriceable minutes "
            "after pricing it correctly. A failure no longer overwrites a "
            "success.",
            "Pricing now has a deadline. Three uncapped attempts, each letting "
            "the index client back off five times, could hold the webhook open "
            "for ninety seconds — long enough for Helius to give up and "
            "redeliver the same buy, which is where duplicate cards came from.",
            "<code>/walletcheck</code> and the scan cards said the same "
            "thing the same wrong way — <i>Net worth could not be priced</i> "
            "for a wallet that had simply sold out. All three cards now read "
            "the one function, and <code>/walletcheck</code> asks the chain "
            "for a floor before it gives up.",
            "The size badge and the worth line are decided by one function "
            "instead of two, so <b>WHALE</b> above <i>could not be priced</i> "
            "is no longer expressible — and the badge now checks that the "
            "money is whale-sized, not merely readable.",
        ],
    },
    {
        "version": "2026.09.05.37",
        "headline": "A running departure timer is shown, not restarted",
        "changed": [
            "<code>/terminatebot 3m</code> on a chat that already had a "
            "departure scheduled quietly moved the clock — so checking on a "
            "three-minute timer bought three fresh minutes.",
            "It now shows the one that is running, with the time left on it "
            "and when it lands, and offers the choice: <b>move it to the new "
            "time</b>, <b>leave it as is</b>, or <b>cancel the departure</b>. "
            "With no time given it shows the same card without the move "
            "button.",
        ],
    },
    {
        "version": "2026.09.05.36",
        "headline": "/watch is fixed — the fault was mine, not the index",
        "changed": [
            "<code>/watch</code> failed for hours saying <i>the price index is "
            "not answering</i>. It was not the index. The per-chat starting cap "
            "added two releases ago read a variable that only exists when the "
            "token is <b>new</b>, so watching a token that already had an entry "
            "raised an error — which was caught and reported as an outage.",
            "The first failed attempt created that entry, so every retry "
            "afterwards took the broken path. That is why nothing appeared to "
            "fix it, and why the two releases in between — a fallback for the "
            "resolver and a better error message — were both aimed at the "
            "wrong thing. They were worth having; they were not this.",
            "A crash inside the bot now says so, names the exception, and says "
            "retrying will not help. Reporting a bug in here as somebody "
            "else's service being down is what made this take as long as it "
            "did.",
        ],
    },
    {
        "version": "2026.09.05.35",
        "headline": "A failed watch says which index refused",
        "changed": [
            "<i>The price index is not answering</i> named no index, so one "
            "sentence covered a rate limit, an outage and a token that does "
            "not exist — and telling them apart cost a screenshot and a round "
            "trip every time. The message now carries what each index has "
            "actually been doing, the same line <code>/health</code> reports: "
            "<i>dexscreener 3/44 · 429×40 · jupiter fallback 0/6</i>.",
        ],
    },
    {
        "version": "2026.09.05.34",
        "headline": "/watch works again — one index refusing no longer stops it",
        "changed": [
            "<code>/watch</code> was failing in every chat with <i>the price "
            "index did not answer</i>, after three tries, for tokens that "
            "exist. DexScreener was rate-limiting this address hard — "
            "<b>164 refusals out of 226 calls</b> in an hour — and the watch "
            "resolver was the one caller still asking DexScreener alone, while "
            "Jupiter answered the same question on the next line of "
            "<code>/selftest</code>.",
            "It asks both now. A watch needs to know the pool, not the price, "
            "and either index knows it. Verified by placing a watch with "
            "DexScreener forced to fail: same pool, resolved through Jupiter.",
        ],
    },
    {
        "version": "2026.09.05.33",
        "headline": "A rate limit is not a broken bot",
        "changed": [
            "<code>/selftest</code> reported <b>1 broken</b> for a DexScreener "
            "<b>429</b> while Jupiter was answering the same question beside "
            "it — a degraded source, not a fault, and it sent somebody looking "
            "for a problem that was not there. It reads amber now and says "
            "what is covering it.",
            "The amber Telegram line was a webhook error the API had been "
            "holding since the last deploy, with nothing pending behind it. "
            "Every deploy makes one: the container is briefly not there. An "
            "old error with an empty queue now reads green and says how old it "
            "was; a fresh one, or one with updates backed up, still does not.",
            "And the cause: market data is now held for twenty-five seconds "
            "per token. The quote, the chart's scale, an alert's snapshot and a "
            "scan each asked separately, and eight reads of one token cost "
            "eight calls against a free index shared with everyone else on "
            "this address. They cost one now. A failure is never cached, so a "
            "rate limit does not become half a minute of pretending the token "
            "does not exist.",
        ],
    },
    {
        "version": "2026.09.05.32",
        "headline": "\"Since you started watching\" now means the room reading it",
        "changed": [
            "The starting market cap was stored once on the token, by whichever "
            "chat watched it first — so a room that started watching at $3.1M "
            "was told the move since somebody else's $712k. A number about a "
            "decision it never made.",
            "Each chat records its own mark now, alerts and top-up notes are "
            "rendered per chat rather than once for everybody, and the "
            "watchlist reads the same way. Extending a watch moves the clock "
            "and leaves the mark alone: it is not a new decision at a new "
            "price.",
            "Watches placed before this fall back to the old figure rather "
            "than losing it.",
        ],
    },
    {
        "version": "2026.09.05.31",
        "headline": "A watch was listening on one pool out of twenty-three",
        "changed": [
            "Asked after a missed buy — <i>or it bought on a different pool "
            "which the bot didn't watch</i> — and that was right. A watch "
            "registered a single pool with Helius. The token in question "
            "trades across <b>23</b>, and the deepest carried <b>78.6%</b> of "
            "the day's volume, so roughly <b>one buy in five happened where "
            "the bot was not listening</b> and could never have alerted.",
            "A watch now listens on the five deepest pools, skipping any with "
            "under a thousand dollars in them — that is essentially all real "
            "volume without flooding the webhook with dust.",
            "Watches made before this are widened automatically on the next "
            "sweep and the webhook re-synced, so nothing has to be set up "
            "again.",
            "Also: <i>woke up 0 days before the buy</i> now reads in the units "
            "it happened in — moments, minutes, an hour. The rest of that card "
            "was checked against the chain and was correct: $1,046 across "
            "three positions, an $18.9M cap, and the 22k bought is the 21k "
            "held.",
        ],
    },
    {
        "version": "2026.09.05.30",
        "headline": "\"Woke up 0 days before the buy\"",
        "changed": [
            "The waking span is usually minutes — a wallet is funded and buys "
            "straight after — and it was being rounded into days. It reads in "
            "the units it happened in now: <i>moments</i>, <i>21 minutes</i>, "
            "<i>an hour</i>, <i>2 hours</i>, then days, months and years as "
            "before.",
            "The numbers on that card were checked against the chain and were "
            "right: the wallet holds <b>$1,046</b> across three priced "
            "positions, the token's cap is <b>$18.9M</b>, and the buy of 22k "
            "ZCAT is the 21k it holds now. Only the wording was wrong.",
        ],
    },
    {
        "version": "2026.09.05.29",
        "headline": "A wallet funding itself no longer hides that it was dormant",
        "changed": [
            "Reported with the wallet and the token: one silent for <b>15 "
            "days</b> was funded from Kraken, bought twenty-one minutes later, "
            "and no alert fired. Dormancy was measured to the wallet's most "
            "recent transaction — which was its own funding — so the gap came "
            "out as <b>thirty seconds</b> and the wallet read as busy.",
            "It now measures the quiet before the wallet <i>woke up</i>, "
            "stepping over the run of transactions the buy belongs to: funded, "
            "wrapped, swapped. A wallet dormant for weeks that is funded from "
            "an exchange and buys minutes later is the more interesting "
            "version of dormant, not the less.",
            "The step-over is bounded — an episode is at most an hour between "
            "transactions, three hours end to end, twelve transactions — so a "
            "wallet trading every half hour all week is still not dormant. "
            "That limit was the risk, and it is tested from both sides.",
            "Cards say both halves now: <i>silent for 15 days</i> and <i>woke "
            "up 21 minutes before the buy and moved straight into it</i>. "
            "Without the second line the first contradicts a transaction list "
            "with activity minutes before the buy.",
        ],
    },
    {
        "version": "2026.09.05.28",
        "headline": "Notable wallets show what the position actually cost",
        "changed": [
            "A wallet card carried one entry price and it was the <i>first</i> "
            "one. On a wallet that bought thirty-four times that says almost "
            "nothing — the first buy can be a hundredth of the size of the "
            "rest.",
            "It now shows both: <b>Entry first $1.2M mc</b> and <b>Avg entry "
            "$2.4M mc across 34 buys</b>, with the move measured against the "
            "average rather than the first, because the average is what the "
            "position cost. A wallet that bought once still shows one line.",
            "The number was already being computed — every buy valued at the "
            "price when it happened, for the profit figures — and had simply "
            "never been printed. A token with no indexed pool still says so "
            "rather than inventing either figure.",
        ],
    },
    {
        "version": "2026.09.05.27",
        "headline": "The event path stops stalling the bot",
        "changed": [
            "Every webhook event writes to the database at least once, and "
            "every buy of a watched token rewrote the entire watch file — both "
            "inside the event loop, so both held up every Telegram reply "
            "behind them. Measured, not guessed: <b>2.2ms</b> per database "
            "write and <b>21ms</b> per watch save.",
            "The database now reuses one connection with the write-ahead log "
            "on: <b>0.03ms</b> per write, sixty times cheaper. Worth saying "
            "that the obvious fix was wrong — turning the log on <i>without</i> "
            "reusing the connection made it slower, because every new "
            "connection has to attach the log. Four combinations were timed "
            "before anything was changed.",
            "The watch file's per-buy bookkeeping is coalesced to at most one "
            "write every two seconds and no longer pretty-printed: <b>0.3ms</b> "
            "in a burst instead of 21ms each. Watches themselves still write "
            "through, so a restart can lose at most a moment of "
            "duplicate-suppression state and never a watch.",
        ],
    },
    {
        "version": "2026.09.05.26",
        "headline": "The what's-new note can go to one person",
        "changed": [
            "<b>/announce &lt;id or name&gt;</b> proposes it to that one chat "
            "instead of every chat — an id nobody has redeemed a code with is "
            "allowed too, since somebody who has only ever talked to the bot "
            "has no row on the access list. It still arrives in your DMs with "
            "the exact text and recipient, and still goes nowhere until you "
            "press the button.",
            "Found while building it: proposal ids came from the clock alone, "
            "so two made in the same second shared one and the second quietly "
            "replaced the first — approving what you had just read would have "
            "sent something else. Each proposal gets its own id now.",
        ],
    },
    {
        "version": "2026.09.05.25",
        "headline": "A card can no longer contradict its own badge",
        "changed": [
            "An alert read <b>🚨 WHALE</b> directly above <i>Wallet worth could "
            "not be priced</i>. Those are two statements and one of them is "
            "false, with nothing to say which — and that wallet holds $230,835 "
            "across ten positions, which the same code reads correctly when "
            "asked now.",
            "The rule was already in place where the labels are decided: a "
            "whale claim is dropped when the money cannot be priced. What "
            "allowed the contradiction through was the alert being assembled "
            "by spreading the whole wallet record into it, so which value the "
            "card saw depended on key ordering rather than on intent. Every "
            "field the card reads is now named explicitly.",
            "And the card enforces it too, whatever it is handed: no value, no "
            "whale badge. The alert still goes out — it just says <b>BUYER</b> "
            "and reports what it actually knows.",
        ],
    },
    {
        "version": "2026.09.05.24",
        "headline": "Privacy mode is re-read while running",
        "changed": [
            "It is flipped in BotFather, not here, and the bot only asked "
            "Telegram at boot — so the moment it was turned off the running "
            "process carried on reporting the old answer on "
            "<code>/health</code> and in what it told rooms about themselves.",
            "It is re-read every half hour now, and a change is announced in "
            "the home rooms rather than quietly corrected — including the part "
            "Telegram requires and nobody remembers: <b>groups the bot was "
            "already in need it removed and re-added</b>, because the setting "
            "only applies when a bot joins.",
        ],
    },
    {
        "version": "2026.09.05.23",
        "headline": "The privacy trap is written down",
        "changed": [
            "<b>When a command does nothing in a group</b> is now a section in "
            "the admin half of <code>/help</code>: what is actually happening "
            "(Telegram never delivers it, so nothing here can answer or even "
            "notice), the addressed form as the immediate workaround, and the "
            "two permanent fixes — admin rights, or Group Privacy off in "
            "BotFather followed by removing and re-adding the bot, which is "
            "the step people miss.",
            "It also names what else privacy costs — pasting a contract "
            "address on its own stops working entirely — and points at "
            "<code>/health</code>, which says which state you are in.",
        ],
    },
    {
        "version": "2026.09.05.22",
        "headline": "Two bugs from one screenshot",
        "changed": [
            "<code>/terminatebot 1003707400468 4d</code> answered <i>no chat "
            "matching</i> for a chat whose id is <code>-1003707400468</code>. "
            "Ids were compared as text, so a dropped minus sign made it a "
            "different chat. All three shapes people copy now match: with the "
            "sign, without it, and the bare internal id.",
            "The refusal was also printed twice. The webhook waits for the "
            "handler before answering Telegram, and a slow one — a cold "
            "container just after a deploy is enough — gets the whole update "
            "redelivered, so the command runs again. Update ids are remembered "
            "now and a repeat is ignored. That was never only cosmetic: a "
            "scheduled departure would have been set twice, and a redelivered "
            "flag or watch the same.",
        ],
    },
    {
        "version": "2026.09.05.21",
        "headline": "Schedule the bot out of a chat you are not in",
        "changed": [
            "<code>/terminatebot</code> only worked from inside the room, "
            "which is no use for a private server somebody is testing the bot "
            "in. It now takes a chat: <code>/terminatebot Jeets Always Win "
            "5d</code>, by name or by id, from anywhere. An ambiguous name "
            "lists the matches with their ids rather than guessing, and the "
            "home rooms are never a target.",
            "<b>/chats</b> has a <b>⏳ Terminate</b> button on every row for "
            "the same thing without typing an id — it asks how long, from now "
            "to thirty days.",
            "Either way the room is told before the clock starts, and access "
            "there ends when the bot goes, so coming back needs a fresh code.",
        ],
    },
    {
        "version": "2026.09.05.20",
        "headline": "The handle notice is gone",
        "changed": [
            "It fired after commands that had worked. Under privacy mode the "
            "only commands that reach the bot are the addressed ones — so the "
            "notice only ever appeared in front of somebody already using the "
            "handle correctly, to tell them about a problem they had solved "
            "before it spoke. It had no honest trigger and it is removed.",
            "The information stays where it belongs: in the greeting when the "
            "bot joins a room, and in <code>/help</code>.",
        ],
    },
    {
        "version": "2026.09.05.19",
        "headline": "An optimisation pass, and a public note that needs signing",
        "changed": [
            "<b>/announce</b> (admin) writes the public what's-new note — for "
            "the rooms rather than for whoever runs this — and proposes it "
            "through the approval gate. It arrives in your DMs with the exact "
            "text and the exact list of chats, groups and direct messages "
            "both, and goes nowhere until you press the button.",
            "A failed market read was being fetched twice. The card fetches it "
            "first for the chart, and passing the failure along as <i>nothing "
            "supplied</i> made the quote go and ask again — six calls, with "
            "the retry and the Jupiter fallback behind each, to learn the same "
            "thing.",
            "The repair sweep opened a fresh connection pool per wallet it "
            "retried; it opens one for the sweep now, and closes it even if "
            "something throws.",
            "Two caches had no ceiling: the token cache kept an entry per mint "
            "ever seen for the life of the process, and the holder-snapshot "
            "spacing map kept a row per token ever watched. Both are bounded "
            "now — slow leaks in something that runs for weeks.",
            "A helper left behind by an earlier fix is gone, found by a sweep "
            "for functions nothing calls. That is the shape of the bug that "
            "once left the alert filter defined and never called for four "
            "releases.",
        ],
    },
    {
        "version": "2026.09.05.18",
        "headline": "The handle notice explains each command, not each room",
        "changed": [
            "It was sent once per group per week, so somebody who learned it "
            "for <code>/price</code> and then typed <code>/scan</code> got the "
            "same silence with nothing to explain it. The notice names a "
            "command, so it now fires once for each command a room tries — up "
            "to five a day, which covers working through the ones you use "
            "without lecturing a busy room.",
        ],
    },
    {
        "version": "2026.09.05.17",
        "headline": "Watching something already watched now asks",
        "changed": [
            "<code>/watch</code> on a token this chat is already watching used "
            "to quietly reset the clock. It now says what is set — how long is "
            "left, when it ends, the cap now against the cap the watch began "
            "at — and offers <b>+6h</b>, <b>+1d</b>, <b>+3d</b>, a custom "
            "length, <b>stop watching</b>, or leave it alone.",
            "Added time is added to what is left rather than replacing it: "
            "+1d on a watch with four days to run means five.",
            "Stopping from that card also drops the pool from the webhook, so "
            "a stopped watch really stops rather than quietly streaming on.",
        ],
    },
    {
        "version": "2026.09.05.16",
        "headline": "/holders — how many hold it, and which way that is going",
        "changed": [
            "<b>/holders &lt;mint&gt;</b> gives the count now and the change "
            "over an hour, six hours and a day — arrivals and departures as "
            "counts, not just percentages, with what the number was at the "
            "start of each window. Buttons for 6h, 12h, 24h and 3d, and one "
            "back to the price card.",
            "<b>/holders &lt;mint&gt; 14h</b> — any window you like. That one "
            "cannot be fetched: no free index stores a holder series you can "
            "query at an arbitrary offset. So the bot keeps its own. Every "
            "time it learns a count — a /price, a /holders, a token being "
            "watched — it writes the number down, and any window it has a "
            "snapshot for is answered exactly.",
            "A token it has never seen says so plainly and starts recording "
            "from that moment, rather than dressing up the day figure as an "
            "answer to a fourteen-hour question. Which of the two sources "
            "answered is always on the card.",
            "The handle correction now names the command you actually typed. "
            "It said <code>/watch</code> whatever you had used, which read as "
            "a correction about something else entirely.",
        ],
    },
    {
        "version": "2026.09.05.15",
        "headline": "The first command in a group explains the one that vanished",
        "changed": [
            "Typing <code>/watch &lt;mint&gt; 5d</code> in a group where the "
            "bot is not an admin does nothing at all, because Telegram never "
            "delivers it — there is no message to answer and no silence to "
            "notice. What the bot can do is take the first command that <i>does"
            "</i> arrive, which is somebody having just retyped it with the "
            "handle, and explain why they had to.",
            "So it does, once per group: plain commands never reach me here, "
            "address them as <code>/watch@phookabot</code>, and making me an "
            "admin fixes it for good. Never in a direct message, never where "
            "the bot is already an admin, and never when the check itself "
            "fails — telling a room its commands do not work when they do is "
            "worse than saying nothing.",
        ],
    },
    {
        "version": "2026.09.05.14",
        "headline": "\"Wallet worth\" now says which of three things it means",
        "changed": [
            "An alert read <i>Wallet worth could not be priced</i> about a "
            "wallet that reads perfectly well — it holds nothing at all, "
            "having bought and sold out. Holding nothing and being unreadable "
            "are different facts and were printed as the same one.",
            "Four states now, each said plainly: <b>$111k across 4 "
            "positions</b>; <b>empty</b> — nothing priced in it right now; "
            "<b>$41 in SOL</b> when only the token side failed; and <i>could "
            "not be priced</i>, which is now reserved for a lookup that "
            "actually failed.",
            "When the indexer will not answer, the chain is asked directly — "
            "one <code>getBalance</code>, one credit, a definite number about "
            "SOL. A floor beats a shrug, and the indexer needs a wallet to be "
            "indexed before it will price it, which a wallet minutes old is "
            "not.",
        ],
    },
    {
        "version": "2026.09.05.13",
        "headline": "The market cap leads the watch alert, and the watch itself",
        "changed": [
            "Setting a watch now tells you the market cap it starts from. It "
            "never did — which made every alert afterwards measure against a "
            "number nobody had been shown: <i>up 87% since you started "
            "watching</i> means nothing without it.",
            "On the alert, the cap was a clause inside the buy sentence — "
            "<i>already 6+ transactions on this token at $1.3M mc</i> — and "
            "then again, differently, four lines below. Two mentions of the "
            "one number the alert is opened for, neither of them where the eye "
            "lands. It now leads the card in its own marked line, with the "
            "move since the watch began beside it.",
        ],
    },
    {
        "version": "2026.09.05.12",
        "headline": "Addresses say which is which, and the credit meter can be corrected",
        "changed": [
            "Every address on every card is now labelled <b>🪙 CA</b> or "
            "<b>👤 Buyer</b>. A tracked-wallet alert carried two bare base58 "
            "strings, one at the top and one at the bottom, which look "
            "identical at a glance — and the watch alert called the same thing "
            "<i>Token</i>, so there were two names for one field.",
            "The Helius meter read 11.8k against a dashboard showing 140,598, "
            "which is mostly one thing: the meter counts from the moment it was "
            "switched on and the dashboard counts the whole billing cycle. The "
            "card now says how many hours it has actually measured.",
            "The rest is that per-call credit costs are published figures "
            "applied by hand. <b>/usage &lt;number&gt;</b> records what the "
            "dashboard says; two of those bracket an interval this also "
            "measured, and the ratio between them is the real cost of these "
            "calls. After the second reading the card carries the correction "
            "and applies it.",
        ],
    },
    {
        "version": "2026.09.05.11",
        "headline": "The card leads with what it is opened for",
        "changed": [
            "Market cap, the day's move and what is happening in the last hour "
            "now sit together in the one quoted block at the top. Telegram "
            "draws a coloured rule beside a quote and that rule is the "
            "strongest mark on the card — it had been marking the liquidity "
            "and the holder list, which is the wrong way round.",
            "Everything after it — liquidity, volume, holders, authorities — is "
            "supporting detail and now reads as such: unmarked, in order, below "
            "the numbers people actually paste an address to see.",
        ],
    },
    {
        "version": "2026.09.05.10",
        "headline": "Two numbers that could be misread",
        "changed": [
            "<b>−28% 24h</b> now reads <b>▼ 28% in 24h</b>. The minus was a "
            "hyphen at reading size and the number ran into the window, so it "
            "looked like two figures. The arrow says the direction before the "
            "digits do, and the hour line no longer repeats its own window.",
            "The holder spread was <b>2.5·2.4·2.3·2.3·2.1%</b> — which looks "
            "exactly like one number. It now reads <b>biggest wallets: 2.5% · "
            "2.4% · 2.3% · 2.3% · 2.1%</b>, with each wallet carrying its own "
            "per cent sign and the row saying what the numbers are.",
        ],
    },
    {
        "version": "2026.09.05.09",
        "headline": "The price card, grouped",
        "changed": [
            "Ten facts in ten consecutive lines is a wall — every line opening "
            "with a different symbol, nothing telling the eye where one subject "
            "ends and the next starts. The card is now four parts: what it is "
            "worth, what is happening in it, who holds it, and what to know "
            "before touching it. The two blocks of detail sit in quotes, which "
            "Telegram draws a rule beside.",
            "The headline carries the three things anyone reads first — ticker, "
            "market cap, 24h move — before any detail at all.",
        ],
    },
    {
        "version": "2026.09.05.08",
        "headline": "A refused index call no longer empties the card",
        "changed": [
            "Two <b>/price</b> cards came back with no price, no market cap, no "
            "liquidity and no volume — one for a token minutes old, one for "
            "POGGERS, which has four live pools. In both cases a single "
            "DexScreener call had been refused or had timed out, and the card "
            "was built from nothing rather than from somewhere else.",
            "Three fixes. A refused call is retried once. When DexScreener "
            "still has no price, <b>Jupiter answers instead</b> — it carries "
            "price, market cap, liquidity, 24h and 1h volume, buys against "
            "sells, holder count, age and both authorities, and it has "
            "launchpad tokens from their first trade, which DexScreener does "
            "not until the curve migrates. That was the whole reason a "
            "minutes-old token showed nothing.",
            "The chart follows: a launchpad token's pool id from Jupiter is "
            "the mint itself, which has no candles, so the real pool is looked "
            "up and the chart draws anyway.",
            "How both indexes are behaving — how many calls, how many refused, "
            "which status codes, how often the fallback was needed — is now on "
            "<code>/health</code>. The failure was invisible from outside, "
            "which is why it took two reports to place.",
        ],
    },
    {
        "version": "2026.09.05.07",
        "headline": "Two false statements on alert cards, and a way to go back for what failed",
        "changed": [
            "An alert said <i>Wallet worth could not be priced</i> and <i>No "
            "trading record found for this wallet</i>. Both were untrue: that "
            "wallet prices fine, and GMGN had six buys, two sells and its own "
            "<code>fresh_wallet</code> tag on it. Two lookups had been "
            "rate-limited in the second the alert was built, and the card "
            "printed the failures as findings.",
            "Cards now separate the two claims. <i>No trading record found</i> "
            "means GMGN was asked and had nothing; <i>could not read its "
            "trading record</i> names what went wrong and says it is not the "
            "same as having none. Same for pricing.",
            "The record lookup waited 20 seconds against a throttle that "
            "spaces every GMGN call in the bot two seconds apart — a busy "
            "moment put it behind a queue and it gave up. Sixty now, and "
            "pricing gets a third attempt.",
            "<b>What could not be read is written down and retried later.</b> "
            "The alert itself waits for nothing — one line, no extra call — "
            "and the minute worker goes back for it when nothing is queued. "
            "What comes back lands in the cache the next alert reads, so the "
            "same wallet's next buy already has it. Failures and recoveries "
            "are counted on <code>/health</code>, because a silent failure "
            "printed as a fact is how this started.",
        ],
    },
    {
        "version": "2026.09.05.06",
        "headline": "Scans move at the speed the rate limit allows",
        "changed": [
            "A scan was measured before anything was touched: 75 seconds, of "
            "which 41 was enrichment and 20 was the trader records. The "
            "enrichment was running five wallets at a time, which reached five "
            "calls a second against a limit of eight — the workers, not the "
            "limit, were the bottleneck. Twelve now, with the same throttle "
            "guarding the key. <b>Enrichment: 41s to 33s.</b>",
            "The deploy transaction, the holder list and the market data are "
            "three separate questions about the same token and were asked one "
            "at a time. They now go together. <b>Opening: 7.7s to 5.4s.</b>",
            "What was <i>not</i> touched, deliberately: the two-second spacing "
            "on GMGN's per-wallet win rate, which is 20 seconds of every scan. "
            "That tier bans for overuse, and a faster scan is not worth a dead "
            "key. The rest of a scan is now bounded by rate limits rather than "
            "by waiting on itself.",
        ],
    },
    {
        "version": "2026.09.05.05",
        "headline": "The bot asks before it speaks to anyone else",
        "changed": [
            "Anything the bot wants to say to chats that did not ask for it — "
            "the addressing notice, a lockdown warning, whatever comes next — "
            "is now a proposal rather than a send. It arrives as a direct "
            "message to the owner with the exact text and the exact list of "
            "rooms, and nothing moves until the button is pressed. Discarding "
            "is one press and needs no reason.",
            "The queue is on disk, so a redeploy between proposing and "
            "deciding does not lose it, and a proposal lapses after a day "
            "because these describe the state of the bot right now. An owner "
            "who cannot be reached is not consent: it stays queued.",
            "<b>/walletcheck is about two and a half times faster</b> — 13 "
            "seconds to 5. It made four independent lookups one after another, "
            "so Helius sat idle while GMGN was being waited on and the other "
            "way round. They run together now, and one failing no longer takes "
            "the rest down with it. Same numbers out, checked against the old "
            "path side by side.",
        ],
    },
    {
        "version": "2026.09.05.04",
        "headline": "/health is a command now, not only a URL",
        "changed": [
            "<b>/health</b> (admin) — lockdown, group reach, storage and the "
            "running release, instantly. It was an HTTP endpoint, so typing it "
            "in the chat got silence, which is a reasonable thing to try when "
            "the bot has gone quiet and a poor thing to be met by.",
            "It reads nothing over the network, which is the point: it answers "
            "when things are broken. <code>/selftest</code> is still the one "
            "that goes and asks every dependency whether it is alive.",
        ],
    },
    {
        "version": "2026.09.05.03",
        "headline": "Faster cards, and groups get told why they were ignored",
        "changed": [
            "Commands were silent in every group except this one. The cause was "
            "Telegram's privacy mode: a bot that is not an admin of a group is "
            "never shown plain messages, so <code>/price &lt;mint&gt;</code> "
            "was not being ignored — it was never delivered. Addressed "
            "commands, <code>/price@phookabot &lt;mint&gt;</code>, always "
            "arrive. Making the bot an admin of the group fixes it for good.",
            "Because the failing command never arrives, nothing can answer it. "
            "So the bot now speaks first: every group where this is true gets "
            "one message listing the commands in full, ready to copy. It is "
            "sent once a week at most, never to a group where the bot is "
            "already an admin, and never to direct messages, which are not "
            "affected.",
            "<b>/price is about twice as fast.</b> It was making nine "
            "sequential calls where three round trips do — one of them fetched "
            "metadata the card never prints, at ten times the credits — and "
            "the chart waited for all of them before it started drawing. The "
            "reads now run together, the chart runs alongside them, and the "
            "holder count asks for one page rather than three unless the first "
            "comes back full.",
            "<b>/watch is roughly ten times faster</b> to set up: it was "
            "reading the mint account for a ticker the pool lookup had already "
            "handed it, three calls earlier.",
            "The same token asked about twice inside a minute is answered from "
            "memory, so a second person running /price on what someone just "
            "pasted gets it instantly. <b>🔄 Refresh</b> always goes and looks "
            "again.",
            "Whether the bot is locked down, whether it can hear groups, and "
            "which release is running are now on <code>/health</code> — the "
            "three things that silence it, none of which could be checked "
            "without guessing.",
        ],
    },
    {
        "version": "2026.09.05.02",
        "headline": "The quote card has a chart, and the key has a meter",
        "changed": [
            "<b>/price</b> now draws the chart. Candles from GeckoTerminal, "
            "priced in market cap rather than dollars per token, with the "
            "volume underneath and the current cap called out on the axis — "
            "and the scale is anchored so the right-hand edge equals the "
            "number printed on the card. A token with no candles still gets "
            "the card; the picture is never the reason it fails to arrive.",
            "The card itself is laid out the way the bots everybody already "
            "reads lay it out: one fact per line, label first, no blank lines. "
            "It fits in a photo caption, which is what lets the chart and the "
            "numbers arrive as one message.",
            "<b>/usage</b> (admin) — what the Helius key has cost this month, "
            "what is spending it, and whether the pace lasts the month. Helius "
            "gives an API key no way to read its own usage, so this is counted "
            "at the one place every call passes rather than fetched: the calls "
            "are exact, the credits are an estimate from their published "
            "costs, and the card says so.",
            "The home group is told when the month crosses 50, 75, 90 and 100 "
            "percent of the allowance, once each, plus a line every day for "
            "what the day before cost. The point is a warning with time to act "
            "— the alternative is finding out because scans started failing.",
        ],
    },
    {
        "version": "2026.09.05.01",
        "headline": "/price — the quick look, before the slow one",
        "changed": [
            "<b>/price &lt;mint&gt;</b> answers <i>what is this</i> in about a "
            "second: price, market cap, liquidity and how many times the cap it "
            "is, 24h and 1h volume, the last hour's buys against its sells, how "
            "many hold it, how much the biggest few hold, whether mint and "
            "freeze are still live, the age, the pools and the socials.",
            "It is the shallow half of a scan on purpose. Who those holders are, "
            "when they got in and how many wallets were made yesterday still "
            "takes <b>/scan</b> — which is now a button under the quote rather "
            "than a command to retype the address into. <b>👀 Watch</b> and the "
            "chart are there too.",
            "Not rationed, because it costs two or three calls rather than a "
            "scan's hundreds. Pasting an address in the chat now offers "
            "<b>💰 Price</b> beside the watch durations.",
            "Two things it deliberately will not do: guess. Reading every token "
            "account of a large token takes longer than a quote should, and the "
            "pages come back unsorted — so a partial read gives the top of a "
            "<i>sample</i>. Caught in testing, where PUMP came out as \"top 10 "
            "hold 0%\" and wrapped SOL as \"271 trillion percent\". The "
            "concentration now comes from the one call that is sorted by "
            "balance, pools and vaults are counted separately from wallets, and "
            "when a number cannot be measured the card says so instead of "
            "printing one.",
        ],
    },
    {
        "version": "2026.09.04.22",
        "headline": "You can tell the bot what a wallet is",
        "changed": [
            "<b>/flag &lt;address&gt; &lt;what&gt;</b> — the bot cannot tell a named "
            "caller from any other whale, and you can. Flag one as "
            "<code>kol</code>, <code>smart</code>, <code>bot</code>, "
            "<code>mm</code>, <code>exchange</code>, <code>insider</code>, "
            "<code>team</code> or <code>scam</code>, with a note, and every "
            "alert from that wallet afterwards says so.",
            "Four of those kinds are a mute rather than a label: a wallet "
            "flagged as a bot, a market maker, an exchange or a scam stops "
            "producing alerts. That is the point of recognising one.",
            "Flags are shared — a wallet is the same wallet in every chat, and "
            "recognising one once should mean nobody has to again. Whoever set "
            "one can take it back with <b>/unflag</b>, and so can an admin.",
            "<b>/flaglist</b> — the whole list as a page you can work: what "
            "each wallet was called, who said so and when, a button to remove "
            "any of them, and one to add another by hand.",
            "The bot still never claims <i>market maker</i> on its own. It "
            "guessed that from a transaction count once, was wrong, and the "
            "guess is gone for good — the label now exists only when a person "
            "puts it there.",
        ],
    },
    {
        "version": "2026.09.04.21",
        "headline": "The position is counted from the first transaction",
        "changed": [
            "The position summary read one page of history — a hundred "
            "transactions — so its totals meant \"recently\" rather than \"since "
            "this wallet started\", which is not the question anyone was asking. "
            "It now pages back to the token account's first transaction. On the "
            "wallet from the reports that is 110 transactions rather than 100, "
            "and the net moves from −$66.9k to <b>−$75.7k</b>.",
            "The transaction count on the card is exact when the full history "
            "was read: \"already 109 transactions on this token\" rather than "
            "\"100+\", which was an artefact of the first page and not a fact "
            "about the wallet. The plus sign survives only where the read was "
            "genuinely capped.",
        ],
    },
    {
        "version": "2026.09.04.20",
        "headline": "Every top-up now shows where the wallet actually stands",
        "added": [
            "A buy that is not a first buy carries the whole position: how many "
            "times it has bought and sold this token, what it put in, what it "
            "took out, what it is still holding against what that cost, and the "
            "net — split into realised and on-paper.",
            "Read from the token account's own transactions, so it is the "
            "wallet's real record rather than anybody's summary of it, and it "
            "costs one extra call on a card that only fires every fifteen "
            "minutes per wallet.",
            "The window is named. A hundred transactions is the most that can be "
            "read at once, so a wallet past that reads \"its last 100 "
            "transactions\" instead of \"since its first buy\" — the difference "
            "changes what the totals mean. SOL is valued at today's price "
            "throughout, and the card says so.",
        ],
    },
    {
        "version": "2026.09.04.19",
        "headline": "The transaction check is mandatory now",
        "changed": [
            "<b>No buy alert goes out until the chain has said whether it is a "
            "first buy.</b> The token account's history is read, tried three "
            "times, and if it still will not answer the alert is dropped rather "
            "than hedged. A sentence that reads as a first buy when nothing was "
            "checked is worse than no message.",
            "The wording follows the count and only the count: zero prior "
            "transactions is <b>First buy</b>, anything above it is <b>Added — "
            "already N+ transactions on this token</b>. There is no third "
            "wording, because there is no third thing the bot is allowed to "
            "believe.",
            "A failed read releases the wallet rather than remembering it, so "
            "its next buy is judged from scratch instead of inheriting the "
            "failure.",
        ],
    },
    {
        "version": "2026.09.04.18",
        "headline": "The guard that was never called, and a claim that should never have been made",
        "fixed": [
            "<b>The check that stops a card claiming what it cannot show was "
            "never running.</b> It was written four releases ago, then an edit "
            "rewrote the block it sat in and took the call with it, leaving the "
            "function behind. Its test kept passing because it called the "
            "function directly — so a guard nothing reached looked healthy. That "
            "is why WHALE kept appearing above \"wallet worth could not be "
            "priced\". It is wired in, proven to fire, and there is now a test "
            "that asserts the call exists rather than the helper.",
            "<b>An unread history is no longer reported as a first buy.</b> When "
            "the lookup fails the card says only \"Bought $X at $Y mc\" — no "
            "claim about whether anything came before it. Every fix until now "
            "addressed why the lookup failed; none addressed what to print when "
            "it does, which is why the same wrong sentence survived three "
            "reports.",
        ],
    },
    {
        "version": "2026.09.04.17",
        "headline": "One release note per release",
        "fixed": [
            "The last note arrived twice. A rolling deploy runs the old instance "
            "and the new one together for a few seconds, both read the old "
            "version, and both decided they were the one to announce it. Each "
            "boot now writes a token with the version and re-reads it before "
            "speaking, so whichever wrote last says it and the other stays quiet.",
            "I was also posting these by hand at push time while the bot posted "
            "them on boot, which the bot had no way to know about. Only the bot "
            "posts them now.",
        ],
    },
    {
        "version": "2026.09.04.16",
        "headline": "Withdrawing the market-maker label",
        "fixed": [
            "<b>The MARKET MAKER label added two releases ago is gone.</b> It "
            "fired on any wallet with dozens of trades on one token, and the "
            "wallet it was built for turned out to be an ordinary very active "
            "trader — 341 tokens in a month, 820 buys against 382 sells. A "
            "transaction count cannot separate market making from busy trading, "
            "because what separates them is whether the flow is balanced, and "
            "counting signatures does not say which direction any of them went. "
            "The count itself stays on the card, which is the honest version of "
            "the same observation.",
            "The history lookup behind that count is tried twice now. A single "
            "failure cost both the top-up detection and everything built on it, "
            "which is how a wallet with a hundred prior transactions was called "
            "a first buyer even after the check existed.",
        ],
    },
    {
        "version": "2026.09.04.15",
        "headline": "The buy market cap is back on the buy line",
        "fixed": [
            "Buy alerts stopped saying the market cap the buy happened at. It "
            "was lost a release earlier, when that line was rewritten to tell a "
            "first buy from a top-up and the rewrite replaced the cap along with "
            "the wording. It is the number the alert exists for — $312 at a "
            "$236k cap and $312 at forty million are not the same event — and it "
            "is now asserted on every branch of that wording so a future rewrite "
            "cannot quietly drop it again.",
        ],
    },
    {
        "version": "2026.09.04.14",
        "headline": "Buy alerts say what the token looks like, not just the buy",
        "added": [
            "One line of token context under every buy: liquidity, what has "
            "traded today, the move today, and how old the pool is. A $1k buy "
            "reads completely differently against $40k of liquidity than against "
            "two million, and an alert that named the size without naming what it "
            "was spent into asked you to go and look that up. The data was "
            "already being fetched for the market cap and thrown away.",
        ],
    },
    {
        "version": "2026.09.04.13",
        "headline": "A market maker is no longer read as a whale taking a position",
        "added": [
            "A buyer with dozens of trades already on the token it just bought is "
            "flagged <b>MARKET MAKER</b>, and that badge leads because it changes "
            "what every other one on the row means. Two-way flow is inventory, "
            "not conviction. Counted from the same transaction history that tells "
            "a first buy from a top-up, so it costs nothing extra.",
        ],
        "fixed": [
            "<b>If you are seeing \"first buy seen\" and \"could not be priced\" "
            "on wallets that are neither, the running build is behind.</b> The "
            "wallet from the last report reads 99 prior transactions and prices "
            "at $1.2m across 26 positions on the current code; the card said "
            "neither. A deploy resolves it.",
        ],
    },
    {
        "version": "2026.09.04.12",
        "headline": "The access list is two pages with buttons",
        "changed": [
            "<code>/chats</code> was one flat list of every chat with access, "
            "mixing people and rooms. A direct message is one person; a group is "
            "somewhere one code let everybody in and you have no idea who is "
            "there. They are read for different reasons, so they get a page each "
            "— tabbed, paged, with the other tab showing its count so switching "
            "is a decision rather than a guess.",
            "Each row carries how long they have had access, when they last used "
            "it, which code let them in, whether they ever finished setup, and a "
            "revoke button. <code>/dmuser</code> opens the same list on the "
            "direct-messages page.",
        ],
    },
    {
        "version": "2026.09.04.11",
        "headline": "Every chat sets its own alert thresholds",
        "changed": [
            "<code>/set</code> now changes thresholds <b>for the chat it is typed "
            "in</b>. They were one global set, so tuning for one room retuned "
            "every other room — silently, with no way for those rooms to see it "
            "had happened. Defaults are exactly what they are today; a chat that "
            "changes nothing notices nothing.",
            "<code>/add</code>, <code>/remove</code> and <code>/set</code> are no "
            "longer admin-only. Each acts on the chat it is typed in, so the room "
            "decides what it follows and what is worth interrupting it for.",
            "<code>/settings</code> shows this chat's values, marks the ones it "
            "chose itself, and lists separately the few that are shared by "
            "everybody — cluster timing and the per-token cooldown are worked out "
            "once before any chat is considered, so they cannot differ per room. "
            "Asking to change one of those says so rather than failing quietly.",
            "<code>/set min_buy_sol default</code> puts a threshold back.",
        ],
    },
    {
        "version": "2026.09.04.10",
        "headline": "The slash menu only offers what you can actually use",
        "changed": [
            "<code>/add</code>, <code>/remove</code> and <code>/set</code> have "
            "left the slash menu. They are admin commands and were the last "
            "three still being autocompleted for everybody, which offers a room "
            "of people a menu of things they will be refused. They still work, "
            "and they are still documented for the people who have them.",
            "Thirteen commands in the menu, every one usable by anyone in the "
            "chat, and every one documented on the help page that owns it.",
        ],
    },
    {
        "version": "2026.09.04.9",
        "headline": "\"First buy\" now means it, and a switch that stops everything",
        "fixed": [
            "A wallet with <b>a hundred prior transactions</b> on a token was "
            "announced as a first buyer, again and again. The test compared "
            "position value against the buy — and a wallet whose portfolio "
            "cannot be priced looks empty, and empty looked new. It now reads "
            "the token account's own signature history, which is created by the "
            "first buy and touched by every trade after. Checked against the "
            "wallet from the reports: 100 prior transactions, so it is a top-up "
            "and says so.",
            "The card now distinguishes three things it used to say one way: a "
            "genuine first buy, a top-up with the count behind it, and a lookup "
            "that failed — which is hedged rather than claimed.",
            "A revocation notice was never delivered: the code referred to a "
            "constant that had become a function, and the failure was swallowed "
            "by a bare except. It names who to ask now, and a failure is logged.",
        ],
        "added": [
            "<b>/lockdown</b> — stops the bot in every chat except the home "
            "rooms and tells each one it is temporarily paused. "
            "<code>/lockdown off</code> lifts it and tells them again.",
        ],
    },
    {
        "version": "2026.09.04.8",
        "headline": "Admin commands say so, and pages about people stay private",
        "fixed": [
            "<code>/newcode</code> from somebody without access answered \"No "
            "/newcode. Did you mean /newcode?\" — the command fell past its own "
            "handler into the typo suggester, which then suggested it back. "
            "Every admin command now refuses plainly, and the suggester never "
            "proposes the command just typed.",
            "<code>/dmuser</code> showed \"last used never since\" for people who "
            "were plainly using the bot. The activity stamp was written below "
            "the setup gate, so anybody still in setup never recorded any, and "
            "button presses never counted at all. Both fixed, and a blank now "
            "reads \"no activity recorded\" rather than a phrase that parses as "
            "nothing.",
        ],
        "added": [
            "A refresh button on <code>/dmuser</code>, with the time it was read, "
            "so a refresh that finds no changes still visibly refreshes.",
            "<code>/dmuser</code> and <code>/chats</code> are delivered to the "
            "asker privately, even for the owner. They carry other people's "
            "handles, chat ids and the codes they used, and asking for that in a "
            "room used to show all of it to the room.",
        ],
    },
    {
        "version": "2026.09.04.7",
        "headline": "See who has private access, and take it back",
        "added": [
            "<b>/dmuser</b> — everyone using the bot in direct messages, how long "
            "they have had access, when they last used it, which code let them "
            "in, and a revoke button for each. Anybody else who tries it is told "
            "plainly that it is not for them rather than being ignored.",
            "Revoking is a full exit: access, the setup agreement and the record "
            "of having been greeted all go, and the person is told. Starting "
            "again means a fresh code and the whole introduction.",
        ],
    },
    {
        "version": "2026.09.04.6",
        "headline": "You get told when somebody else uses the bot",
        "added": [
            "The home group is told when a third party does something worth "
            "knowing: opens a DM, is added to a group, spends a code, finishes "
            "setup, runs a scan, or knocks on a locked chat. Your own actions "
            "are never reported, nothing that happens in the home rooms is "
            "reported back to them, and the same event from the same chat is "
            "reported once every fifteen minutes rather than every time.",
        ],
        "fixed": [
            "<code>/watch</code> could stop at \"Setting up a watch on…\" and "
            "stay there. Everything inside could retry but nothing was capped, "
            "so one call that hung left the task alive and waiting — which reads "
            "exactly like dead. Each attempt is bounded now, and a hang becomes "
            "a retry and then a clear answer.",
            "The audit side built HTTP clients that retried nothing, so the "
            "first call after an idle spell could die on a closed socket. That "
            "is the \"worked the second time\" pattern, and it is why the watch "
            "hung at all.",
        ],
    },
    {
        "version": "2026.09.04.5",
        "headline": "The bot now tells a group how to reach it",
        "added": [
            "In a group where plain <code>/commands</code> do not arrive, the bot "
            "says so and gives the form that works — <code>/help@phookabot</code>, "
            "tap to copy. It appears on the greeting, the locked notice, "
            "<code>/help</code> and the <code>/terminatebot</code> usage: the "
            "messages that <i>do</i> reach a group. It cannot appear on the "
            "command that failed, because that command was never delivered.",
            "<b>/selftest</b> has a <b>Group reach</b> row saying whether plain "
            "commands reach the bot in the chat it was run from.",
        ],
    },
    {
        "version": "2026.09.04.4",
        "headline": "The home group cannot be terminated by accident",
        "changed": [
            "<b>/terminatebot</b> refuses in the chats named in TELEGRAM_CHAT_IDS. "
            "Everywhere else the bot was invited and can be uninvited; the home "
            "rooms are where the alerts land, and leaving one should be a "
            "deliberate act in Telegram rather than a mistyped duration nobody "
            "notices for five days.",
        ],
        "fixed": [
            "<b>Plain <code>/terminatebot 5d</code> in a group needs one Telegram "
            "setting.</b> A bot that is not an admin only receives commands "
            "addressed to it by name, which is why <code>/terminatebot@phookabot "
            "5d</code> worked and the short form did not. BotFather → /setprivacy "
            "→ Disable fixes it everywhere, and also lets pasting a contract "
            "address in a group offer to watch it — that has never worked in "
            "groups for the same reason.",
        ],
    },
    {
        "version": "2026.09.04.3",
        "headline": "The bug that made a card contradict itself, and a suite so these stop coming back",
        "fixed": [
            "A card could say WHALE above \"wallet worth could not be priced\". "
            "The wallet cache handed every task the same dictionary, so one "
            "lookup failing could blank a figure another task had already read "
            "and drawn a label from. It hands out copies now, and no label goes "
            "out unless the data sent with it supports the claim.",
            "<b>/selftest</b> reported a healthy Helius webhook as empty. Its "
            "list endpoint omits the address list; the single-webhook read has "
            "it. 84 addresses, registered and working.",
        ],
        "changed": [
            "Every bug found today is now a test that fails if it returns — "
            "eighteen checks, no network, run before anything ships. Writing "
            "them found one more: the access-file backup was a write behind, so "
            "restoring it could un-spend a used code.",
        ],
    },
    {
        "version": "2026.09.04.2",
        "headline": "A correction, and exchange detection that looks at the right thing",
        "fixed": [
            "<b>Correction to the last note.</b> It said this bot had no Telegram "
            "webhook and was deaf. That was wrong. The check behind it was run "
            "against @auditwalletbot — the retired bot — not this one. "
            "@phookabot's webhook has been registered and working throughout. "
            "Nothing was broken; the diagnosis was.",
            "\"Exchange\" was a pure size test, so a wallet holding $7.7m of one "
            "memecoin and dust either side of it was called custodial. It now "
            "takes five or more positions worth $100k each — an exchange is "
            "diversified by nature, which is the thing that actually marks one. "
            "The badge reads MAYBE EXCHANGE, because a fund or a treasury looks "
            "identical from here.",
        ],
    },
    {
        "version": "2026.09.04.1",
        "headline": "New commands, a first-run setup, and a lot of failures that used to look like nothing",
        "added": [
            "<b>/watch</b> a token and be told when a whale, a dormant wallet or a "
            "fresh one buys in — paste a contract address and pick a length, or "
            "type it. <b>/watchlist</b> shows what is running.",
            "<b>/trackedwallets</b> — what this chat follows, alerts on or off, "
            "and timed pauses.",
            "<b>/terminatebot 5d</b> — schedule the bot out of a group. Works "
            "without being an admin of it.",
            "<b>/selftest</b> — asks every dependency whether it is answering, "
            "and says which are not.",
            "A first run: a greeting, a code, three short pages to agree to, then "
            "a choice of where to start. Nothing arrives unprompted until it is "
            "answered.",
            "Pasting an address now asks the chain what it is, and offers to "
            "watch a token or check a wallet accordingly.",
        ],
        "changed": [
            "<b>/walletcheck</b> is four pages behind buttons — wallet, verdict, "
            "record, performance — and shows the score behind the verdict, not "
            "just the band.",
            "Alerts are opt-in per chat. A new group is asked whether to keep the "
            "tracked wallets and whether it wants to hear from them.",
            "A wallet's first buy of a watched token gets a full card; every buy "
            "after that is a one-line top-up, and rapid ones are summed rather "
            "than repeated.",
            "Scans and wallet checks are capped at 20 each per day per chat, with "
            "no exemption for the owner. <b>/status</b> shows what is left.",
            "Every tracked-wallet alert says the wallets are still being tested "
            "and is not advice.",
        ],
        "fixed": [
            "An arbitrageur was being called a bot; that one GMGN tag was "
            "responsible for every bot label on a forty-wallet sample.",
            "A wallet buying in fast clips produced several identical alerts at "
            "once.",
            "\"Entry not priced\", \"market cap unavailable\" and \"price "
            "unavailable\" were mostly one failed lookup with no second try. "
            "Prices now come from two independent indexes, and a real gap says "
            "which kind it is.",
            "An 11-month-old wallet was called three days old, because a capped "
            "signature scan was being read as a birthday.",
            "A group could be added and never asked for a code, so long as an "
            "admin was the one typing.",
        ],
        "removed": [
            "<b>/audit</b>, <b>/walletalerts</b>, <b>/id</b> and <b>/tier</b>. The "
            "first two duplicated help pages and <b>/trackedwallets</b>; the "
            "others were setup-time commands nobody was reaching for.",
        ],
    },
]

VERSION = RELEASES[0]["version"]


def card(entry: dict) -> str:
    """One release, as the home room reads it (CARD SYSTEM v3, PANEL budget;
    owner 2026-10-10: "all these alert cards aren't looking good,
    unorganised ... design it like a pro"): line 1 the release and its
    version -- the string /health shows, tap-to-copy -- the headline under
    it, then one titled quote per section and the /help pointer last.

    The entries are trusted HTML written by hand (escaped there: a bare "&"
    once cost four announcements, see the tests), so the items go in as they
    are; only the section titles are cardkit's."""
    from audit import cardkit as kit
    # "known" last, and it exists because a release that adds a chain also has
    # to say what that chain cannot do yet. Without a section for it the lines
    # were written into the entry and silently dropped by this loop, which is
    # the worst of both: the limitation is documented and nobody is told.
    # "notes" is in this list because it was NOT, and nine releases wrote lines
    # into it that nobody ever saw -- the exact failure the paragraph above
    # describes, repeated by the fix for it. The lesson did not take because
    # the loop is the only place that knows which keys exist, and an entry with
    # an unknown key still looks completely correct at the call site.
    secs = [(title, [f"• {i}" for i in (entry.get(key) or [])])
            for key, title in (("added", "Added"), ("changed", "Changed"),
                               ("fixed", "Fixed"), ("removed", "Removed"),
                               ("notes", "Worth knowing"),
                               ("known", "What it still cannot do"))]
    secs = [(t, items) for t, items in secs if items]

    def build(sections, trimmed=False):
        return kit.card(
            kit.head("release", slot_html=f"<code>{kit.esc(entry['version'])}</code>"),
            top=[entry.get("headline")],
            sections=[kit.section(t, *items) for t, items in sections],
            foot=[kit.meta(bits=[
                "…trimmed to fit one message" if trimmed else None,
                "/help for everything it does"])],
            budget=kit.PANEL, name=f"release {entry['version']}")

    def size(sections):
        # The sent length before `fit()` sees it: fit would drop a whole
        # section to make room, and a release note must lose a bullet, said,
        # rather than a section, unsaid.
        head = len(kit.head("release")) + len(kit.esc(entry["version"])) + 16
        line = len(entry.get("headline") or "") + 1
        foot = len("<i>…trimmed to fit one message · /help for everything "
                   "it does</i>") + 2
        return head + line + foot + sum(len(kit.section(t, *items)) + 2
                                        for t, items in sections)

    if size(secs) <= 4096:
        return build(secs)
    # Drop whole bullets from the end and SAY so. This used to be a bare
    # [:4096], which sliced an entry mid-word and dropped the rest without a
    # trace -- a release note quietly losing its last item is the same
    # failure the docstring at the top of this file describes happening
    # twice already, and the only clue was that the card ended in the middle
    # of a sentence.
    while secs and size(secs) > 4096:
        t, items = secs[-1]
        secs = secs[:-1] + ([(t, items[:-1])] if len(items) > 1 else [])
    return build(secs, trimmed=True)


def since(last_version: str | None) -> list[dict]:
    """Entries newer than the one last announced, oldest first.

    An unknown version means the file has been rewritten or the record lost, so
    only the newest entry goes out: replaying months of notes at a room is worse
    than missing one.
    """
    if last_version is None:
        return []
    versions = [r["version"] for r in RELEASES]
    if last_version not in versions:
        return [RELEASES[0]]
    return list(reversed(RELEASES[:versions.index(last_version)]))
