"""MCC competition bot: base version built on our Monte Carlo CFR experiments.

Interface (unchanged from the starter bot): the engine calls `Bot().act(state)` and gets
back one of {"action": "fold"|"check"|"call"} or {"action": "raise", "amount": X}
("raise to X chips in total on this street"). Only actions from state["legal"] are returned.

Dependencies: Python standard library + the `mcc` helper package. Nothing else.
The strategy is explained in STRATEGY.md next to this file.

Layout of this file
    CONFIG             every number worth tuning, in one place
    cards/evaluator    parse "As" style cards, 7-card hand evaluator (for board features)
    board features     threat / scare card / "do my cards improve the board"  (from MCCFR v2)
    HandMemory         what happened earlier in this hand (who bet on which street)
    OpponentModel      how often the opponent folds to our bets and how often it bets
    Bot.act            preflop and postflop decisions, sizing, legal-action safety net
"""

from __future__ import annotations

import math
import random
import time
from typing import Any

import mcc

# --------------------------------------------------------------------------------------
# CONFIG: tune these, nothing else needs to change for a first round of experiments
# --------------------------------------------------------------------------------------
CONFIG = {
    "big_blind": 2,              # warm-up: blinds 1 and 2, 100 chips each

    # Time (platform: 100 ms per decision; bank per half = 500 ms + 15 ms per deal)
    "bank_start": 0.500,         # seconds
    "bank_per_deal": 0.015,
    "bank_reserve": 0.150,       # never plan to spend this part of the bank
    "max_decision": 0.025,       # our own cap per decision, far below the 100 ms limit
    "deals_per_half": 20,        # laps: 20 deals per half (settlement: 50) - used to pace the bank
    "decisions_per_deal": 3,     # our decisions per deal, roughly
    "min_sims": 40,              # below this many affordable sims, use the no-simulation estimate
    "max_sims": 400,

    # Preflop (strength = mcc.preflop_strength, equity vs a random hand, ~0.30..0.85)
    "pre_open_raise": 0.52,      # first in: raise with at least this
    "pre_open_mix": 0.45,        # ...and raise some of the hands between mix and raise
    "pre_open_mix_freq": 0.6,
    "pre_open_play": 0.40,       # first in from the small blind: limp/call with at least this
    "pre_iso_raise": 0.60,       # big blind after a limp: raise with at least this
    "pre_iso_bluff_freq": 0.12,  # ...and raise this share of hands in [0.45, 0.55)
    "pre_3bet": 0.67,            # facing a raise: re-raise with at least this
    "pre_3bet_bluff_freq": 0.08, # ...and bluff re-raise this share of hands in [0.55, 0.60)
    "pre_call_margin": 0.03,     # facing a raise: call if strength > price + margin
    "pre_open_size_bb": 3.0,     # open raise to 3 big blinds
    "pre_iso_size_bb": 4.0,      # raise to 4 big blinds over a limp
    "pre_3bet_mult": 3.0,        # re-raise to 3x the opponent's total

    # Postflop strength classes (on the board-adjusted equity)
    "post_strong": 0.80,
    "post_good": 0.65,
    "post_medium": 0.45,

    # Board awareness (MCCFR v2 lesson: "only the board plays" is much weaker than it looks)
    "board_only_penalty": 0.10,  # per threat level, when my cards add nothing to the board
    "facing_bet_range_discount": 0.12,  # x (bet / pot): a bet means a stronger range than random
    "human_allin_penalty": 0.10, # extra, facing a big bet/all-in on a threatening board, board-only

    # Bluffing (MCCFR self-play bets ~35% of weak hands when checked to)
    "bluff_base": 0.65,          # turn/river weak-hand bluff frequency when checked to
    "cbet_bluff": 0.85,          # flop bluff frequency as the preflop raiser
    "scare_bluff_bonus": 0.3,   # scare card + previous street checked through
    "semi_bluff_raise": 0.08,    # flop raise frequency with a medium/drawy hand facing a bet

    # Calling
    "call_margin": 0.03,

    # Opponent model (adapts after this many observations)
    "opp_min_samples": 15,
    "range_beta": 2.0,           # opponent range at the river: weight exp(beta * bets * (pct - 1/2))

    # Seesaw: value of reaching the river compressed toward 1/2
    "see_k_rat": 0.35,           # slope vs an opponent that says high/low by strength
    "see_k_ah": 0.42,            # slope vs an opponent that always says high
    "see_c_ah": 0.63,            # centre vs an always-high opponent

    # Bazaar pick (table model, ENTSCHEIDUNGSTABELLEN.md section 3)
    "opp_beta": 40.0,            # how greedily the opponent picks (0 = random)
    "pick_random_eps": 0.0,      # share of second-best picks
    "preflop_t1": True,          # preflop strength from table t1 when the opponent card is known
}

RANKS = "23456789TJQKA"
_SEE_RAT = [0.4233, 0.5496, 0.551, 0.5487, 0.5427, 0.5373, 0.5259, 0.5082, 0.5013, 0.4891, 0.4716, 0.4567, 0.4455, 0.557, 0.4163, 0.5468, 0.552, 0.5392, 0.5368, 0.5229, 0.5092, 0.497, 0.4872, 0.473, 0.4573, 0.4479, 0.5581, 0.5546, 0.4133, 0.5449, 0.5468, 0.5335, 0.5183, 0.5079, 0.4965, 0.4829, 0.4663, 0.4537, 0.4469, 0.5551, 0.5587, 0.5518, 0.4152, 0.5451, 0.5388, 0.5315, 0.5109, 0.5016, 0.4808, 0.4712, 0.4547, 0.4464, 0.5494, 0.5466, 0.5538, 0.55, 0.4258, 0.5393, 0.5298, 0.5174, 0.5044, 0.4882, 0.4718, 0.4578, 0.4436, 0.5447, 0.5451, 0.5408, 0.5459, 0.5456, 0.4355, 0.5406, 0.5303, 0.5163, 0.499, 0.4792, 0.4597, 0.4456, 0.5352, 0.5317, 0.5287, 0.5395, 0.5372, 0.5476, 0.456, 0.5325, 0.5256, 0.5058, 0.4862, 0.4644, 0.4487, 0.5176, 0.5186, 0.5168, 0.5196, 0.5253, 0.5375, 0.5391, 0.4825, 0.527, 0.5125, 0.4932, 0.4683, 0.4522, 0.5118, 0.508, 0.5075, 0.5109, 0.5134, 0.5244, 0.5337, 0.5334, 0.5035, 0.5249, 0.5091, 0.4838, 0.4585, 0.4999, 0.4986, 0.4938, 0.4917, 0.4968, 0.5083, 0.5146, 0.5204, 0.5316, 0.5314, 0.5114, 0.4908, 0.4718, 0.4837, 0.4844, 0.479, 0.4831, 0.4819, 0.49, 0.4968, 0.5021, 0.5177, 0.5196, 0.5501, 0.4923, 0.4737, 0.4703, 0.4708, 0.4685, 0.4683, 0.4703, 0.4734, 0.477, 0.4805, 0.495, 0.5006, 0.5025, 0.57, 0.4795, 0.4609, 0.4636, 0.4639, 0.4615, 0.4584, 0.4607, 0.4635, 0.4662, 0.4716, 0.4841, 0.4854, 0.4924, 0.5981]
_SEE_AH = [0.5901, 0.5675, 0.5714, 0.5726, 0.5721, 0.5693, 0.5751, 0.5813, 0.5876, 0.5996, 0.599, 0.6037, 0.624, 0.5889, 0.6061, 0.575, 0.5863, 0.5829, 0.5858, 0.5812, 0.5897, 0.5969, 0.608, 0.6067, 0.611, 0.6311, 0.5929, 0.5959, 0.6195, 0.5864, 0.5919, 0.5865, 0.5838, 0.5902, 0.5958, 0.6085, 0.6074, 0.6121, 0.6364, 0.5922, 0.6057, 0.6066, 0.6341, 0.5988, 0.5977, 0.5959, 0.5982, 0.5982, 0.6102, 0.6123, 0.6159, 0.6367, 0.5929, 0.6027, 0.6114, 0.6163, 0.6555, 0.6067, 0.611, 0.6123, 0.6108, 0.6179, 0.6189, 0.6243, 0.6372, 0.5895, 0.6055, 0.6047, 0.6163, 0.6238, 0.6713, 0.6262, 0.6224, 0.6236, 0.6272, 0.6232, 0.6292, 0.6439, 0.5976, 0.6014, 0.6059, 0.6149, 0.6292, 0.6432, 0.6968, 0.6325, 0.6413, 0.64, 0.6367, 0.6354, 0.6477, 0.6006, 0.6093, 0.6091, 0.6163, 0.6294, 0.6395, 0.6486, 0.7289, 0.6509, 0.6556, 0.6517, 0.6474, 0.6596, 0.6089, 0.6169, 0.6158, 0.6164, 0.6283, 0.64, 0.6577, 0.6642, 0.7518, 0.6727, 0.6709, 0.6655, 0.669, 0.6194, 0.6271, 0.6273, 0.628, 0.6334, 0.6441, 0.6562, 0.6705, 0.6863, 0.7818, 0.6754, 0.6778, 0.6855, 0.6186, 0.6247, 0.6272, 0.6309, 0.6358, 0.6402, 0.6539, 0.6661, 0.6856, 0.6894, 0.7995, 0.676, 0.6841, 0.6224, 0.6294, 0.6317, 0.6342, 0.6415, 0.6473, 0.652, 0.6633, 0.6807, 0.6915, 0.6901, 0.8195, 0.6889, 0.6432, 0.6504, 0.6571, 0.6552, 0.6554, 0.6617, 0.6654, 0.676, 0.6843, 0.7002, 0.6983, 0.7041, 0.8487]


def _class_index(a: int, b: int) -> int:
    ra, rb = a >> 2, b >> 2
    hi, lo = max(ra, rb), min(ra, rb)
    if ra == rb:
        return hi * 13 + hi
    return hi * 13 + lo if (a & 3) == (b & 3) else lo * 13 + hi

SUITS = "cdhs"

# Bazaar tables (bazaar/tables/*.csv, equity x 10000). T1: hand class -> 13 x 4 digits,
# opponent card rank A..2. T0: hand class -> equity vs random. T2: clash equity by rank 2..A.
_T1 = {
    "AA": "9089862485778532839083468387844884418552844885958719", "KK": "6817891084718405839383498308821582638223831784068502", "QQ": "6618674386578319837181898177815481778171824983088422", "JJ": "6616662565028327828280598082807381238107808381978179",
    "TT": "6418650263616358821780948083796379477928798880378150", "99": "6070624761826206605279877933786877697710784977787956", "88": "6007598760396021594560917742771376477612783777187808", "77": "5857595359075715584457525878759575237641756276437703",
    "AKs": "6969718967816703657366726643660266186613660467496777", "AKo": "6953713365776497649664926464643463326418644665546614", "ATs": "5739621862646170716066306462656865876512658966346777", "AJs": "6062615761367202661265806525644865486602659166916689",
    "AQo": "6500590971586369644364326477640463486406645664756683", "AQs": "6668612672436677663966596569659965306623658066736897", "AJo": "6063594859577025634063496451638964626555651464006645", "KQs": "4090660968666542644865226408653464886448645265796580",
    "A8s": "4878601358885880586758866988643264306456640765076581", "ATo": "5597598459025754702165376338639263486358639364546535", "KQo": "3700645867596374631462926262624262206255634464486426", "66": "5753564557635627564656305750577772987389734975027524",
    "KJo": "3721608857836661632361886167614162076223630563486367", "KJs": "4106618760596822634965336519642165786322671565786567", "A7s": "4512585457975897582058465927703763126382634065126549", "A9s": "5290601557695979585070416408640862636416657165696650",
    "K9s": "3888541358475759581967396368630262526292638763056510", "A8o": "4670579656855631569056606872632861686176625364236480", "QJs": "4197412762986370645363376404632662966313627164606577", "55": "5696560154435427543554875504555455557038732873587302",
    "KTo": "3760563357605693663763286214624860936197641664036415", "A5s": "4223585758495843579958226037590660017037647664356422", "A9o": "5076572756895796559769106282622963066266631163906424", "KTs": "4047602460845949666365116408639864096365655565626516",
    "A4s": "3982584758805832575958145814588758466009704564316371", "A7o": "4218570756395605558157345694701762266099623263296212", "QTs": "4209414557845952642064076328634862916260637864536432", "A6s": "4189595357305684576758575847584070746299642864666543",
    "QJo": "3862380161006241624561266127618561686048616161826313", "A3s": "3918584057435834560556635566569358155824591772386552", "QTo": "3907396656945607629661426002619261526127604362386298", "Q9s": "4045402654705737562763426225616662086247624363496268",
    "A2s": "3814578057405674571657755707568957125861585759837287", "K8s": "3822491157605709573756156614629262686252638063226526", "K7s": "3856452457045646564456435656666360996156627463526396", "A6o": "3797578355365485548755135594561069046166626263066351",
    "A5o": "3731579356135615560656465516566857676959630865186371", "JTs": "4333416641305958609862196197615962196282620763586342", "K9o": "3535510355955618543465086106615760936068610363276374", "K6s": "3676423157605661561656475698564165776189618962236251",
    "Q8s": "3779383749535674555955236290616560946101615161426286", "A4o": "3689560355755507549355645560572955365769691662606418", "A3o": "3583560355985472543355285517563156195719576370236313", "Q9o": "3726378951385532545161426055596360286012602961586328",
    "J9s": "4119409640375366556660286082605460086041615861426348", "44": "5387540653855318524151565301527654545469699971927188", "Q7s": "3751371145435493544254705559623859085922603860486102", "A2o": "3453558454355263524653495387545855615539565757797030",
    "K4s": "3529395556075557559555155567561555825767660060766273", "K8o": "3443464755135399533754146481601959896010612862036142", "K6o": "3317395255105247539254875468546963535916607360196137", "K7o": "3386431853745468528854435628645058595995598160746141",
    "T9s": "4240416540814145540857166068610760036052617860066217", "JTo": "3957387738705709596760826130612560525856596661186218", "K5o": "3360373953565216534354175317546555356507602259856012", "K3s": "3561376254435519545554855475550955185577580767236190",
    "J9o": "3717370736675224548358445961593360826012590460706105", "Q8o": "3548350845595413535653336122602059765824591560255982", "J7s": "3888387137594532544053925495589558305807602460426081", "33": "5212524252385238500452455036503651665106515867246938",
    "K5s": "3675394255575482562155165609569856776620620362386162", "Q5s": "3764369640315512542053375547538954896252596258876077", "Q6s": "3753365542355453546755815480563462325876608562086158", "J8s": "4033402639774939537656836039604960965906612861446113",
    "K2s": "3548375755065485534853905459549654175528562957666733", "Q7o": "3413334442285252517752575243608657875823572658966060", "T9o": "3832376939283786519255335906579857225724590458086010", "K4o": "3278350554475201531551645407523854135457641259105980",
    "T8s": "4051401140424138495254925683592759395883584059846132", "K3o": "3260344954295309520751295167528853935327532664555953", "J8o": "3634357836084627524652785857578658505726586958395874", "K2o": "3187336653085171521251515199517452075320537954326523",
    "Q3s": "3567358038045355530252185241537754045467540162496024", "22": "5167501150664927484948934920488749575006504950786432", "Q4s": "3703372537935417532052685547536854335544618259166107", "Q5o": "3318334836065292515550825218525152726026567758535914",
    "T8o": "3777377236643676472350795485575456435602569758095785", "J5s": "3713375236134021527252685317534554045913572159905855", "J6s": "3696372836974220543352505303532457775769577258715910", "97s": "3969410139243928383646615120529856245696576058085915",
    "Q2s": "3488361337195277521952535248540953475387555255046319", "98s": "4101415941684174402650335356594557635826594260465969", "T5s": "3607362136073597383650395170503052375426567155975665", "J3s": "3589360835133767504952265112519552225317531558335932",
    "Q6o": "3422337339225272528752555326519160515754576658415980", "Q4o": "3465335435725089502850865128506551505202609457815841", "T7s": "4025399539763872468654375231548158175722584858895982", "Q3o": "3096317033825100507150984968501451385124519261195657",
    "J7o": "3489344934684220511851315224588558375719570857525852", "J6o": "3317332231703874505850715067508356005547565756165752", "J4s": "3695367436073813512351635235523153135288573358085933", "87s": "4129409540794062405839564603502856045616567057375781",
    "98o": "3844380338023841374647805153557354575607559657195699", "T6s": "3900381837353740425152025200525954365745558958165903", "96s": "3987390338433782385042725067514152045593558557205877", "T7o": "3675360634783528433449815138546255435637562155345663",
    "J2s": "3490345535433643498849915192510151885201530252585910", "J5o": "3417337933133689509350294939496851395700562755395623", "T3s": "3541362634853575370050485016500951255022524655245733", "86s": "3982389439043801402038774340502950025431543356235547",
    "Q2o": "3138310432904984497849394947516051255104519853336092", "76s": "3995396639483990397239174163429246675323539854845527", "J4o": "3272325732773479500949384943496850234977549556435626", "97o": "3858377237923575362643834869505554265463547755395659",
    "T4s": "3513359835883556374550505018504450925191545656775657", "T6o": "3493348933783319390549814866497854005433548256435602", "85s": "3850381639383732392938084122481649784860537253795493", "96o": "3539364935383586344337654882490148905223542354045533",
    "87o": "3777378236183638370036534369484053655208541155505592", "T2s": "3623352935243499369048984967491950225018507550925615", "J2o": "3117309430993330477848484813483049184911506651485681", "93s": "3599362334833663336236654706493348544786506951425412",
    "T5o": "3188336532423232363448704859479449285222529054775544", "95o": "3401341932873372332036174798470648074924525752745384", "86o": "3623352836723593355836084103474146495146523854445438", "95s": "3671375237793749368339624868494549305132547855125618",
    "J3o": "3144330932793412484649384808499749735016512256685517", "65s": "4009405641353955388439634023401440814384514852035268", "T4o": "3202327532973230350149144824480247734863518552885397", "75s": "3861387940003952390539363926409448714639511752175481",
    "92s": "3562356235673511344335854783471048284760500249775084", "64s": "3892386237763793377039093752390738114493434551025122", "94s": "3623368335583552352837974883492948244954504953165346", "T3o": "3186314731203247342047124783471547514873499851935371",
    "84s": "3686354737203683365036833801473346764775476053685267", "65o": "3666366036683692358236533718386836544077488348744949", "76o": "3743371737543705380037033715412344305072511252585193", "94o": "3196321432323234320634154578462444654634473851495169",
    "T2o": "3108323831033101329046444768467947044755481348615228", "93o": "3138324932673146307334004524459246694478468948415066", "85o": "3491350834703445339435283678476845934537521851545108", "74s": "3821378236883631372336433691383547034640452751725229",
    "73s": "3566374435373586361836583566359945584573458444385219", "54s": "3859395038673879389039613967402241183866424250575080", "84o": "3267329233773235324733493411434844384564455449834992", "92o": "3106317330793038304333384448445044024508454146324929",
    "83s": "3487360434663453348235143669464347014616472546425326", "63s": "3723375237393653371337333693373836264460449942284938", "75o": "3439366436313494356134993607375244964278489249235192", "82s": "3420354935573462338035413705459346794660466549134788",
    "53s": "3668371838363738366937593829392039663774454941804886", "62s": "3410347335673623353536133510363534684309442743474139", "64o": "3449349134633395351033273563353834254402399148704876", "43s": "3581377737433724380037533722381739193817366237874841",
    "72s": "3478348834633473342235053547346644324414440444824341", "74o": "3341344533313398339234693463342244614405424848785014", "54o": "3557361436443594352335923674365437193511371846304752", "42s": "3439363637493533367336153614366136893775346942793767",
    "32s": "3377349835943423348934963667352436833778387835713727", "52s": "3619364635753638361537403723361237433628437643684009", "82o": "3106305631223083301230983257434743364383433943964481", "63o": "3411331833473353331832603346335932154220420739424708",
    "43o": "3397343234283446341134293435347535293623333735594590", "73o": "3135319732273163325931433362322742184268427341134863", "83o": "3133318731303071316230733262423843734367446242825072", "53o": "3336350334323297349133723439343435013432407337524570",
    "72o": "3153302530583076297030383137324641103953412142194001", "52o": "3214335531763172316733133373333033883121406240993610", "62o": "3094300832473102319430393232331231393968416541443832", "32o": "3161323231593089322933603257331933873336350631053326",
    "42o": "3095311832083140305333393306328535893376316639243411",
}
_T0 = {
    "AA": 8465, "KK": 8165, "QQ": 8042, "JJ": 7725, "TT": 7433, "99": 7170, "88": 6863, "77": 6678, "AKs": 6668, "AKo": 6552,
    "ATs": 6542, "AJs": 6520, "AQo": 6518, "AQs": 6460, "AJo": 6402, "KQs": 6310, "A8s": 6247, "ATo": 6230, "KQo": 6193, "66": 6192,
    "KJo": 6168, "KJs": 6158, "A7s": 6140, "A9s": 6138, "K9s": 6105, "A8o": 6088, "QJs": 6085, "55": 6075, "KTo": 6072, "A5s": 6048,
    "A9o": 6038, "KTs": 6027, "A4s": 6012, "A7o": 5992, "QTs": 5980, "A6s": 5925, "QJo": 5842, "A3s": 5832, "QTo": 5815, "Q9s": 5775,
    "A2s": 5760, "K8s": 5742, "K7s": 5738, "A6o": 5725, "A5o": 5690, "JTs": 5687, "K9o": 5672, "K6s": 5638, "Q8s": 5637, "A4o": 5633,
    "A3o": 5630, "Q9o": 5620, "J9s": 5607, "44": 5557, "Q7s": 5542, "A2o": 5540, "K4s": 5538, "K8o": 5497, "K6o": 5480, "K7o": 5463,
    "T9s": 5450, "JTo": 5415, "K5o": 5377, "K3s": 5377, "J9o": 5373, "Q8o": 5372, "J7s": 5372, "33": 5363, "K5s": 5352, "Q5s": 5342,
    "Q6s": 5332, "J8s": 5317, "K2s": 5255, "Q7o": 5247, "T9o": 5223, "K4o": 5202, "T8s": 5183, "K3o": 5152, "J8o": 5120, "K2o": 5098,
    "Q3s": 5098, "22": 5085, "Q4s": 5082, "Q5o": 5065, "T8o": 5033, "J5s": 5005, "J6s": 5000, "97s": 4992, "Q2s": 4982, "98s": 4978,
    "T5s": 4973, "J3s": 4967, "Q6o": 4940, "Q4o": 4930, "T7s": 4912, "Q3o": 4903, "J7o": 4883, "J6o": 4810, "J4s": 4778, "87s": 4757,
    "98o": 4743, "T6s": 4735, "96s": 4717, "T7o": 4710, "J2s": 4678, "J5o": 4648, "T3s": 4632, "86s": 4613, "Q2o": 4597, "76s": 4588,
    "J4o": 4578, "97o": 4560, "T4s": 4560, "T6o": 4525, "85s": 4517, "96o": 4487, "87o": 4468, "T2s": 4468, "J2o": 4422, "93s": 4415,
    "T5o": 4403, "95o": 4400, "86o": 4385, "95s": 4357, "J3o": 4348, "65s": 4315, "T4o": 4302, "75s": 4302, "92s": 4298, "64s": 4258,
    "94s": 4253, "T3o": 4213, "84s": 4192, "65o": 4178, "76o": 4130, "94o": 4118, "T2o": 4112, "93o": 4112, "85o": 4112, "74s": 4102,
    "73s": 4088, "54s": 4083, "84o": 4062, "92o": 4025, "83s": 3998, "63s": 3958, "75o": 3940, "82s": 3932, "53s": 3895, "62s": 3853,
    "64o": 3845, "43s": 3820, "72s": 3775, "74o": 3753, "54o": 3750, "42s": 3742, "32s": 3735, "52s": 3727, "82o": 3702, "63o": 3685,
    "43o": 3657, "73o": 3643, "83o": 3593, "53o": 3560, "72o": 3495, "52o": 3398, "62o": 3345, "32o": 3317, "42o": 3282,
}
_T2 = [4169, 4300, 4389, 4561, 4602, 4763, 4870, 5052, 5253, 5463, 5594, 5843, 6173]


def hand_class(a: int, b: int) -> str:
    """Hand class name like AA, AKs, AKo (cards as ints: rank = c >> 2, suit = c & 3)."""
    ra, rb = a >> 2, b >> 2
    if ra == rb:
        return RANKS[ra] * 2
    hi, lo = (ra, rb) if ra > rb else (rb, ra)
    return RANKS[hi] + RANKS[lo] + ("s" if (a & 3) == (b & 3) else "o")


def t1_equity(a: int, b: int, opp_rank: int) -> float:
    """Equity of hand (a, b) against a known opponent card of rank opp_rank (0 = 2 .. 12 = A)."""
    row = _T1[hand_class(a, b)]
    k = (12 - opp_rank) * 4
    return int(row[k:k + 4]) / 10000.0


def _t0_rank_means() -> list[float]:
    """Mean t0 equity of (X, card of rank r) over the unknown card X, per rank r."""
    out = []
    for r in range(13):
        tot, n = 0.0, 0
        for q in range(13):
            if q == r:
                tot += 3 * _T0[RANKS[r] * 2]
                n += 3
            else:
                hi, lo = max(q, r), min(q, r)
                tot += 3 * _T0[RANKS[hi] + RANKS[lo] + "s"] + 9 * _T0[RANKS[hi] + RANKS[lo] + "o"]
                n += 12
        out.append(tot / n / 10000.0)
    return out


_T0_RANK = _t0_rank_means()


# --------------------------------------------------------------------------------------
# Cards and a small 7-card evaluator (only used for board features; equity comes from mcc)
# --------------------------------------------------------------------------------------
def str_card(c: int) -> str:
    return RANKS[c >> 2] + SUITS[c & 3]


def parse_card(c: str) -> int:
    c = c.strip()
    r, s = c[:-1].upper(), c[-1].lower()
    if r == "10":
        r = "T"
    return RANKS.index(r) * 4 + SUITS.index(s)


def _straight_top(mask: int) -> int:
    m = (mask << 1) | ((mask >> 12) & 1)  # ace also plays low
    for h in range(13, 3, -1):
        if (m >> (h - 4)) & 0x1F == 0x1F:
            return h - 1
    return -1


_STRAIGHT = [_straight_top(m) for m in range(1 << 13)]


def hand_category(cards: list[int]) -> int:
    """0 high card, 1 pair, 2 two pair, 3 trips, 4 straight, 5 flush, 6 full house,
    7 quads, 8 straight flush. Works for 3..7 cards."""
    counts = [0] * 13
    suit_mask = [0, 0, 0, 0]
    suit_n = [0, 0, 0, 0]
    for c in cards:
        counts[c >> 2] += 1
        suit_mask[c & 3] |= 1 << (c >> 2)
        suit_n[c & 3] += 1
    for s in range(4):
        if suit_n[s] >= 5:
            return 8 if _STRAIGHT[suit_mask[s]] >= 0 else 5
    n4 = counts.count(4)
    n3 = counts.count(3)
    n2 = counts.count(2)
    if n4:
        return 7
    if n3 and (n3 > 1 or n2):
        return 6
    if _STRAIGHT[suit_mask[0] | suit_mask[1] | suit_mask[2] | suit_mask[3]] >= 0:
        return 4
    if n3:
        return 3
    if n2 >= 2:
        return 2
    return 1 if n2 else 0


_MASK_RANKS = [[r for r in range(12, -1, -1) if m >> r & 1] for m in range(1 << 13)]


def _enc(cat: int, ranks: list[int]) -> int:
    v = cat
    for i in range(5):
        v = (v << 4) | (ranks[i] if i < len(ranks) else 0)
    return v


def evaluate7(cards: list[int]) -> int:
    """Full ranking of the best 5 of up to 7 cards; higher is better."""
    counts = [0] * 13
    sm = [0, 0, 0, 0]
    sn = [0, 0, 0, 0]
    for c in cards:
        counts[c >> 2] += 1
        sm[c & 3] |= 1 << (c >> 2)
        sn[c & 3] += 1
    for s in range(4):
        if sn[s] >= 5:
            top = _STRAIGHT[sm[s]]
            return _enc(8, [top]) if top >= 0 else _enc(5, _MASK_RANKS[sm[s]][:5])
    quads, trips, pairs = [], [], []
    for r in range(12, -1, -1):
        n = counts[r]
        if n == 4:
            quads.append(r)
        elif n == 3:
            trips.append(r)
        elif n == 2:
            pairs.append(r)
    allm = sm[0] | sm[1] | sm[2] | sm[3]
    if quads:
        return _enc(7, [quads[0]] + [r for r in _MASK_RANKS[allm] if r != quads[0]][:1])
    if trips and (len(trips) > 1 or pairs):
        return _enc(6, [trips[0], max(trips[1] if len(trips) > 1 else -1, pairs[0] if pairs else -1)])
    top = _STRAIGHT[allm]
    if top >= 0:
        return _enc(4, [top])
    if trips:
        return _enc(3, [trips[0]] + [r for r in _MASK_RANKS[allm] if r != trips[0]][:2])
    if len(pairs) >= 2:
        return _enc(2, pairs[:2] + [r for r in _MASK_RANKS[allm] if r not in pairs[:2]][:1])
    if pairs:
        return _enc(1, [pairs[0]] + [r for r in _MASK_RANKS[allm] if r != pairs[0]][:3])
    return _enc(0, _MASK_RANKS[allm][:5])


def sim_equity(hole: list[int], board: list[int], opp_known: int | None, dead: list[int],
               sims: int, rng: random.Random) -> float:
    """Win chance by simulation. If one opponent card is known (Bazaar), it is fixed and
    only the opponent's other card and the rest of the board are random."""
    used = set(hole) | set(board) | set(dead)
    if opp_known is not None:
        used.add(opp_known)
    rest = [c for c in range(52) if c not in used]
    need_opp = 1 if opp_known is not None else 2
    need = need_opp + 5 - len(board)
    score = 0.0
    for _ in range(sims):
        d = rng.sample(rest, need)
        full = board + d[need_opp:]
        opp = ([opp_known] + d[:1]) if opp_known is not None else d[:2]
        a, b = evaluate7(hole + full), evaluate7(opp + full)
        score += 1.0 if a > b else (0.5 if a == b else 0.0)
    return score / sims


def market_info(state: dict[str, Any]) -> tuple[int | None, list[int]]:
    """Bazaar round: (the opponent's known card or None, market cards out of play).
    Uses state.get so it works in every round."""
    market = state.get("market") or []
    if not market:
        return None, []
    hole = state.get("hole", [])
    dead = [parse_card(c) for c in market if c not in hole]
    opp_pick = state.get("opp_pick")
    if state.get("clash") or opp_pick is None or not (0 <= opp_pick < len(market)):
        return None, dead
    known = parse_card(market[opp_pick])
    return known, [c for c in dead if c != known]


# --------------------------------------------------------------------------------------
# Board features (same definitions as mini_holdem/abstraction.py, MCCFR v2)
# --------------------------------------------------------------------------------------
def _straight_possible(ranks: list[int]) -> bool:
    rs = set(ranks)
    if 12 in rs:
        rs.add(-1)
    return any(len(rs & set(range(lo, lo + 5))) >= 3 for lo in range(-1, 9))


def threat(board: list[int]) -> int:
    """0..2: how many kinds of strong hands the board allows (pair -> full house,
    3 suited -> flush, 3 ranks in a 5-window -> straight)."""
    if len(board) < 3:
        return 0
    ranks = [c >> 2 for c in board]
    suits = [c & 3 for c in board]
    t = 0
    if len(set(ranks)) < len(ranks):
        t += 1
    if max(suits.count(s) for s in range(4)) >= 3:
        t += 1
    if _straight_possible(ranks):
        t += 1
    return min(t, 2)


def board_features(hole: list[int], board: list[int]) -> tuple[int, bool, bool]:
    """(threat, scare card just came, my hole cards improve on the board)."""
    thr = threat(board)
    scare = len(board) > 3 and thr > threat(board[:-1])
    improved = hand_category(hole + board) > hand_category(board)
    return thr, scare, improved


def quick_strength(hole: list[int], board: list[int]) -> float:
    """No-simulation estimate of the win chance, used when the time bank is low.
    Made-hand category, counting only what the hole cards add to the board."""
    mine, base = hand_category(hole + board), hand_category(board)
    table = [0.30, 0.55, 0.72, 0.82, 0.88, 0.90, 0.95, 0.98, 0.99]
    if mine == base:  # hole cards add nothing: judge by high cards only
        return 0.25 + 0.02 * max(c >> 2 for c in hole)
    eq = table[mine]
    if mine == 1:  # pair: better if it is the top pair
        pair_rank = max(r for r in range(13) if sum(1 for c in hole + board if c >> 2 == r) == 2)
        top_board = max(c >> 2 for c in board)
        eq += 0.10 if pair_rank >= top_board else -0.05
    return eq


# --------------------------------------------------------------------------------------
# Memory of the current hand and a light opponent model
# --------------------------------------------------------------------------------------
class HandMemory:
    def __init__(self, key: Any):
        self.key = key
        self.board_len = 0
        self.opp_bet = {}      # street -> opponent put chips in beyond a blind on that street
        self.we_raised = {}    # street -> we raised/bet on that street
        self.preflop_aggressor = False
        self.last_bet_street = None  # street where our latest bet/raise happened


class OpponentModel:
    def __init__(self):
        self.bets_faced = 0      # times the opponent had to answer our postflop bet (flop/turn)
        self.folds = 0           # ...and folded (hand ended right after our bet)
        self.chances = 0         # our postflop decisions where the opponent acted before us
        self.aggressions = 0     # ...and had bet or raised

    def fold_rate(self) -> float | None:
        if self.bets_faced < CONFIG["opp_min_samples"]:
            return None
        return self.folds / self.bets_faced

    def aggression(self) -> float | None:
        if self.chances < CONFIG["opp_min_samples"]:
            return None
        return self.aggressions / self.chances


STREETS = {0: 0, 3: 1, 4: 2, 5: 3}


# --------------------------------------------------------------------------------------
# The bot
# --------------------------------------------------------------------------------------
class Bot:
    def __init__(self) -> None:
        self.rng = random.Random()
        self.mem: HandMemory | None = None
        self.opp = OpponentModel()
        self.see: dict[Any, Any] = {}   # hand -> river table from seesaw()
        self.opp_low_calls = 0          # times the opponent said "low"
        self.opp_high_calls = 0         # times the opponent said "high"
        self.deals = 0          # hands seen in this half (each one adds to the time bank)
        self.spent = 0.0        # seconds charged to the bank so far
        self.sim_cost = self._calibrate()  # seconds per mcc.equity simulation on this machine
        self.own_cost = self._calibrate_own()  # seconds per sim_equity simulation

    def _calibrate_own(self) -> float:
        t = time.perf_counter()
        sim_equity([48, 44], [0, 21, 34], 27, [5, 9], 300, self.rng)
        return max(1e-6, (time.perf_counter() - t) / 300)

    @staticmethod
    def _rank_values() -> list[float]:
        """Average preflop strength of a card of each rank paired with any other card."""
        out = []
        for r in range(13):
            card = RANKS[r] + "s"
            vals = [mcc.preflop_strength([card, RANKS[q] + t]) for q in range(13) for t in "cdh"
                    if not (q == r and t == "s")]
            out.append(sum(vals) / len(vals))
        return out

    @staticmethod
    def _calibrate() -> float:
        """Start-up is not charged to the bank: measure how fast mcc.equity runs here."""
        try:
            mcc.preflop_strength(["As", "Kd"])
            mcc.equity(["As", "Kd"], ["2c", "7h", "9s"], sims=20)  # warm-up
            t = time.perf_counter()
            mcc.equity(["Qh", "Jh"], ["2c", "7h", "9s", "Td"], sims=200)
            return max(1e-6, (time.perf_counter() - t) / 200)
        except Exception:
            return 1e-4

    def bank_left(self, state: dict[str, Any] | None = None) -> float:
        if state is not None and isinstance(state.get("clock_ms"), (int, float)):
            return state["clock_ms"] / 1000.0  # the platform's own number
        c = CONFIG
        return c["bank_start"] + c["bank_per_deal"] * self.deals - self.spent

    def _budget(self, state: dict[str, Any]) -> float:
        """Seconds we may spend on this decision: the bank spread over the rest of the half."""
        c = CONFIG
        total = c["deals_per_half"] if self.deals <= c["deals_per_half"] else 50  # settlement: 50
        deals_left = max(1, total - self.deals + 1)
        future = self.bank_left(state) - c["bank_reserve"] + c["bank_per_deal"] * (deals_left - 1)
        return min(c["max_decision"], future / (deals_left * c["decisions_per_deal"]))

    # ---- Bazaar: choose the second hole card --------------------------------------
    def pick(self, state: dict[str, Any]) -> int:
        t = time.perf_counter()
        try:
            choice = self._pick(state)
            if not isinstance(choice, int) or isinstance(choice, bool) or not 0 <= choice <= 2:
                choice = 0
        except Exception:
            choice = 0
        self.spent += time.perf_counter() - t
        return choice

    def _pick(self, state: dict[str, Any]) -> int:
        """Table model: EV(i) = sum_b P(b) U(i, b); U = t1 vs the opponent's card, t2 on a clash."""
        self._start_hand(state)
        mine = parse_card(state["hole"][0])
        market = [parse_card(x) for x in state["market"]]
        beta = CONFIG["opp_beta"]
        weights = [math.exp(beta * (_T0_RANK[m >> 2] - 0.5)) for m in market]
        tot = sum(weights)
        p_opp = [w / tot for w in weights]
        clash = _T2[mine >> 2] / 10000.0
        evs = []
        for i in range(3):
            ev = p_opp[i] * clash
            for b in range(3):
                if b != i:
                    ev += p_opp[b] * t1_equity(mine, market[i], market[b] >> 2)
            evs.append(ev)
        order = sorted(range(3), key=lambda k: -evs[k])
        if CONFIG["pick_random_eps"] > 0 and self.rng.random() < CONFIG["pick_random_eps"]:
            return order[1]
        return order[0]

    # ---- Seesaw (round 2): say high or low at the river ------------------------------
    def p_rational(self) -> float:
        """Chance the opponent chooses its side by strength (else: always says high)."""
        if self.opp_low_calls > 0:
            return 1.0
        x = 0.5 ** self.opp_high_calls
        return x / (x + 1.0)

    def see_value(self, eq: float) -> float:
        c, p = CONFIG, self.p_rational()
        rat = 0.5 + c["see_k_rat"] * (eq - 0.5)
        ah = c["see_c_ah"] + c["see_k_ah"] * (eq - 0.5)
        return p * rat + (1 - p) * ah

    def seesaw(self, state: dict[str, Any]) -> str:
        t = time.perf_counter()
        side = "high"
        try:
            side = self._seesaw(state)
            if side not in ("high", "low"):
                side = "high"
        except Exception:
            side = "high"
        self.spent += time.perf_counter() - t
        return side

    def _river_table(self, hole_s: list[str], board_s: list[str]) -> tuple[int, list[int], list[float]]:
        """My hand value and, for every opponent combo, its value and its own win chance
        against a random hand (how strong it believes it is)."""
        hole = [parse_card(x) for x in hole_s]
        board = [parse_card(x) for x in board_s]
        used = set(hole) | set(board)
        rest = [c for c in range(52) if c not in used]
        mine = evaluate7(hole + board)
        vals = []
        for i in range(len(rest)):
            a = rest[i]
            for j in range(i + 1, len(rest)):
                vals.append(evaluate7([a, rest[j]] + board))
        srt = sorted(vals)
        n = len(srt)
        import bisect
        pct = [(bisect.bisect_left(srt, v) + 0.5 * (bisect.bisect_right(srt, v) - bisect.bisect_left(srt, v))) / n
               for v in vals]
        return mine, vals, pct

    def _seesaw(self, state: dict[str, Any]) -> str:
        mine, vals, pct = self._river_table(state["hole"], state["board"])
        mem = self.mem
        nb = 0
        if mem is not None and mem.key == self._hand_key({"hand": state.get("hand"), "hole": state["hole"]}):
            nb = sum(1 for k, v in mem.opp_bet.items() if v)
        beta = CONFIG["range_beta"] * nb
        wts = [math.exp(beta * (q - 0.5)) for q in pct] if beta else [1.0] * len(pct)
        tw = sum(wts)
        w = sum(x * (1.0 if mine > v else (0.5 if mine == v else 0.0)) for v, x in zip(vals, wts)) / tw
        self.see[state.get("hand")] = (mine, vals, pct, w, wts)
        # Saying high beats saying low exactly when my win chance against the opponent's
        # range is above one half (whatever the opponent says).
        return "high" if w > 0.5 else "low"

    def _river_seesaw(self, state: dict[str, Any], mem: HandMemory) -> dict[str, Any]:
        """River betting once both sides are known."""
        legal, to_call, pot = state["legal"], state["to_call"], state["pot"]
        my, op = state.get("my_side"), state.get("opp_side")
        if my != op:
            # A showdown is a split: calling or raising cannot lose, folding can.
            if "raise" in legal:
                return {"action": "raise", "amount": state["max_raise"]}
            return {"action": "call"} if to_call > 0 else {"action": "check"}
        data = self.see.get(state.get("hand"))
        if data is None:
            self._seesaw({"hole": state["hole"], "board": state["board"], "hand": state.get("hand")})
            data = self.see.get(state.get("hand"))
        mine, vals, pct, w, wts = data
        opp_rational = self.opp_low_calls > 0
        score = tot = 0.0
        for v, q, x in zip(vals, pct, wts):
            if my == "high":
                if opp_rational and q <= 0.5:
                    continue
                r = 1.0 if mine > v else (0.5 if mine == v else 0.0)
            else:
                if q > 0.5:
                    continue
                r = 1.0 if mine < v else (0.5 if mine == v else 0.0)
            score += r * x
            tot += x
        eq = score / tot if tot else 0.5
        r = self.rng.random()
        if to_call == 0:
            if eq >= 0.85:
                return self._bet(state, mem, 0.75, 3)
            if eq >= 0.70:
                return self._bet(state, mem, 0.5, 3)
            if eq < 0.15 and r < 0.15:
                return self._bet(state, mem, 0.6, 3)  # occasional bluff
            return {"action": "check"}
        bet_frac = to_call / max(1, pot - to_call)
        adj = eq - 0.10 * min(bet_frac, 1.5)
        if "raise" in legal and adj >= 0.85:
            return self._bet(state, mem, 1.0, 3)
        if adj > mcc.pot_odds(to_call, pot) + 0.03:
            return {"action": "call"}
        return {"action": "fold"}

    def on_hand_end(self, result: dict[str, Any]) -> None:
        """Learn the opponent's fold rate from how hands end after our flop/turn bets."""
        try:
            if result.get("opp_side") == "low":
                self.opp_low_calls += 1
            elif result.get("opp_side") == "high":
                self.opp_high_calls += 1
            self.see.pop(result.get("hand"), None)
            mem = self.mem
            if mem is not None and mem.last_bet_street in (1, 2):
                self.opp.bets_faced += 1
                if not result.get("showdown") and (result.get("delta") or 0) > 0:
                    self.opp.folds += 1
                mem.last_bet_street = None
        except Exception:
            pass

    # ---- engine entry point ---------------------------------------------------------
    def act(self, state: dict[str, Any]) -> dict[str, Any]:
        t = time.perf_counter()
        try:
            move = self._safe(state, self._decide(state))
        except Exception:
            move = self._fallback(state)
        self.spent += time.perf_counter() - t
        return move

    # ---- bookkeeping ----------------------------------------------------------------
    @staticmethod
    def _hand_key(state: dict[str, Any]) -> Any:
        h = state.get("hand")
        return ("hand", h) if h is not None else ("hole", tuple(state["hole"]))

    def _start_hand(self, state: dict[str, Any]) -> HandMemory:
        """Open a new HandMemory when a new hand begins (from pick() or the first act())."""
        key = self._hand_key(state)
        mem = self.mem
        if mem is None or mem.key != key or ("hand" not in str(key[0]) and len(state["board"]) < mem.board_len):
            if mem is not None and mem.last_bet_street in (1, 2):  # no on_hand_end: assume a fold
                self.opp.bets_faced += 1
                self.opp.folds += 1
            mem = self.mem = HandMemory(key)
            self.deals += 1
        return mem

    def _track(self, state: dict[str, Any]) -> HandMemory:
        board_len = len(state["board"])
        mem = self.mem
        new_hand = mem is None or mem.key != self._hand_key(state) or (
            state.get("hand") is None and board_len < mem.board_len)
        if not new_hand and mem.last_bet_street in (1, 2):
            # Our last action was a flop/turn bet. If a new hand starts now, the opponent folded.
            if STREETS.get(board_len, 3) > mem.last_bet_street or state["to_call"] > 0:
                self.opp.bets_faced += 1  # called (next street) or raised (still facing a bet)
                mem.last_bet_street = None
        if new_hand:
            mem = self._start_hand(state)
        mem.board_len = board_len
        street = STREETS.get(board_len, 3)
        blind = CONFIG["big_blind"] if street == 0 else 0
        if state["opp_street_bet"] > blind:
            mem.opp_bet[street] = True
        if street > 0:
            self.opp.chances += 1
            if state["to_call"] > 0:
                self.opp.aggressions += 1
        return mem

    # ---- decisions ------------------------------------------------------------------
    def _decide(self, state: dict[str, Any]) -> dict[str, Any]:
        mem = self._track(state)
        if not state["board"]:
            return self._preflop(state, mem)
        if "my_side" in state:
            if state.get("opp_side") == "low":
                self.opp_low_calls += 0  # counted in on_hand_end
            return self._river_seesaw(state, mem)
        return self._postflop(state, mem)

    def _preflop(self, state: dict[str, Any], mem: HandMemory) -> dict[str, Any]:
        c, bb, r = CONFIG, CONFIG["big_blind"], self.rng.random()
        s = self._preflop_strength(state)
        to_call, legal = state["to_call"], state["legal"]
        raised = state["opp_street_bet"] > bb

        if not raised:
            if to_call == 0:  # big blind after a limp
                if s >= c["pre_iso_raise"] or (0.45 <= s < 0.55 and r < c["pre_iso_bluff_freq"]):
                    return self._raise_to(state, mem, c["pre_iso_size_bb"] * bb, street=0)
                return {"action": "check"}
            # small blind, first in
            if s >= c["pre_open_raise"] or (s >= c["pre_open_mix"] and r < c["pre_open_mix_freq"]):
                return self._raise_to(state, mem, c["pre_open_size_bb"] * bb, street=0)
            if s >= c["pre_open_play"]:
                return {"action": "call"}
            return {"action": "fold"}

        # Facing a raise
        price = mcc.pot_odds(to_call, state["pot"])
        stack_left = self._stack_left(state)
        if "raise" in legal and (s >= c["pre_3bet"] or (0.55 <= s < 0.60 and r < c["pre_3bet_bluff_freq"])):
            if to_call < 0.35 * stack_left:  # still room for a real re-raise
                return self._raise_to(state, mem, c["pre_3bet_mult"] * state["opp_street_bet"], street=0)
            return self._raise_to(state, mem, state.get("max_raise", 0), street=0)  # shove
        margin = c["pre_call_margin"]
        if to_call >= 0.4 * stack_left:  # big decision: demand more
            margin += 0.05
        if s > price + margin:
            return {"action": "call"}
        return {"action": "fold"}

    def _postflop(self, state: dict[str, Any], mem: HandMemory) -> dict[str, Any]:
        c, r = CONFIG, self.rng.random()
        hole = [parse_card(x) for x in state["hole"]]
        board = [parse_card(x) for x in state["board"]]
        street = STREETS.get(len(board), 3)
        thr, scare, improved = board_features(hole, board)
        eq = self._equity(state, hole, board)

        # Board-adjusted strength: equity vs a random hand overrates "the board plays".
        adj = eq
        if not improved:
            adj -= c["board_only_penalty"] * thr

        to_call, pot = state["to_call"], state["pot"]
        legal = state["legal"]
        opp_fold = self.opp.fold_rate()
        opp_aggr = self.opp.aggression()

        raw_adj = adj
        if to_call == 0:
            # --- nobody has bet: value bet, pot control, or bluff
            adj = self.see_value(adj)
            if adj >= c["post_strong"]:
                return self._bet(state, mem, 0.75, street)
            if adj >= c["post_good"]:
                return self._bet(state, mem, 0.5, street) if r < 0.75 else {"action": "check"}
            if adj >= c["post_medium"]:
                return self._bet(state, mem, 0.33, street) if (street == 1 and r < 0.25) else {"action": "check"}
            # weak hand: bluff sometimes
            p = c["cbet_bluff"] if (street == 1 and mem.preflop_aggressor) else c["bluff_base"]
            prev_checked = street >= 2 and not mem.opp_bet.get(street - 1) and not mem.we_raised.get(street - 1)
            if scare and prev_checked:
                p += c["scare_bluff_bonus"]  # represent the card that just came
            if opp_fold is not None:
                p *= 0.4 if opp_fold < 0.30 else (1.4 if opp_fold > 0.55 else 1.0)
            if r < min(p, 0.75):
                return self._bet(state, mem, 0.66 if scare else 0.5, street)
            return {"action": "check"}

        # --- facing a bet: discount for the opponent's range, then raise / call / fold
        bet_frac = to_call / max(1, pot - to_call)  # bet relative to the pot before it
        adj -= c["facing_bet_range_discount"] * min(bet_frac, 1.5)
        big_bet = to_call >= 0.75 * (pot - to_call) or to_call >= 0.9 * self._stack_left(state)
        if big_bet and thr > 0 and not improved:
            adj -= c["human_allin_penalty"]  # a human's big bet here usually has the hand
        if opp_aggr is not None:
            adj += 0.05 if opp_aggr > 0.5 else (-0.05 if opp_aggr < 0.2 else 0.0)
        adj = self.see_value(adj)

        if "raise" in legal:
            if adj >= c["post_strong"] + 0.05:
                return self._bet(state, mem, 1.0, street)
            if street == 1 and c["post_medium"] - 0.10 <= eq < c["post_good"] and r < c["semi_bluff_raise"] and not big_bet:
                return self._bet(state, mem, 1.0, street)
        price = mcc.pot_odds(to_call, pot)
        if adj > price + c["call_margin"]:
            return {"action": "call"}
        return {"action": "fold"}

    # ---- helpers --------------------------------------------------------------------
    def _preflop_strength(self, state: dict[str, Any]) -> float:
        """Preflop win chance. In Bazaar we know one opponent card: simulate against it."""
        known, dead = market_info(state)
        if known is None:
            h = [parse_card(x) for x in state["hole"]]
            k = _class_index(h[0], h[1])
            p = self.p_rational()
            return p * _SEE_RAT[k] + (1 - p) * _SEE_AH[k]
        hole = [parse_card(x) for x in state["hole"]]
        if CONFIG["preflop_t1"]:
            try:
                return t1_equity(hole[0], hole[1], known >> 2)
            except Exception:
                pass
        sims = min(CONFIG["max_sims"], int(self._budget(state) / (self.own_cost * 1.3)))
        if sims < CONFIG["min_sims"]:
            return mcc.preflop_strength(state["hole"])
        return sim_equity(hole, [], known, dead, sims, self.rng)

    def _equity(self, state: dict[str, Any], hole: list[int], board: list[int]) -> float:
        """Win chance. Simulates as much as the time bank allows; uses the known opponent
        card and the dead market cards in the Bazaar round."""
        c = CONFIG
        budget = self._budget(state)
        known, dead = market_info(state)
        if known is not None:
            sims = min(c["max_sims"], int(budget / (self.own_cost * 1.3))) if budget > 0 else 0
            if sims >= c["min_sims"]:
                return sim_equity(hole, board, known, dead, sims, self.rng)
            return quick_strength(hole, board)
        sims = int(budget / (self.sim_cost * 1.3)) if budget > 0 else 0
        if sims < c["min_sims"]:
            return quick_strength(hole, board)
        t = time.perf_counter()
        n = min(sims, c["max_sims"])
        if dead:
            try:
                eq = mcc.equity(state["hole"], state["board"], sims=n, dead=[str_card(x) for x in dead])
            except TypeError:
                eq = mcc.equity(state["hole"], state["board"], sims=n)
        else:
            eq = mcc.equity(state["hole"], state["board"], sims=n)
        per_sim = (time.perf_counter() - t) / min(sims, c["max_sims"])
        self.sim_cost = 0.7 * self.sim_cost + 0.3 * per_sim  # follow the real speed
        return eq

    @staticmethod
    def _stack_left(state: dict[str, Any]) -> int:
        """Chips I can still put in on this street (max_raise is my total for the street)."""
        if "max_raise" in state:
            my_street = state["opp_street_bet"] - state["to_call"]
            return max(1, state["max_raise"] - my_street)
        return 10 ** 9

    def _bet(self, state: dict[str, Any], mem: HandMemory, frac: float, street: int) -> dict[str, Any]:
        """Bet or raise by `frac` of the pot (pot after calling)."""
        target = state["opp_street_bet"] + frac * (state["pot"] + state["to_call"])
        return self._raise_to(state, mem, target, street)

    def _raise_to(self, state: dict[str, Any], mem: HandMemory, target: float, street: int) -> dict[str, Any]:
        if "raise" not in state["legal"]:
            return {"action": "call"} if state["to_call"] > 0 else {"action": "check"}
        lo, hi = state["min_raise"], state["max_raise"]
        amount = int(round(max(lo, min(target, hi))))
        if amount >= 0.7 * hi:  # most of the stack anyway: commit fully
            amount = hi
        mem.we_raised[street] = True
        if street == 0:
            mem.preflop_aggressor = True
        # remember flop/turn bets to learn the opponent's fold rate (not all-ins: those
        # run out to showdown and would look like folds)
        mem.last_bet_street = street if (street > 0 and amount < hi) else None
        return {"action": "raise", "amount": amount}

    @staticmethod
    def _safe(state: dict[str, Any], move: dict[str, Any]) -> dict[str, Any]:
        """Never return an illegal action."""
        legal = state["legal"]
        a = move.get("action")
        if a == "raise":
            if "raise" in legal:
                amt = int(max(state["min_raise"], min(move["amount"], state["max_raise"])))
                return {"action": "raise", "amount": amt}
            a = "call"
        if a == "fold" and state.get("to_call", 0) == 0 and "check" in legal:
            return {"action": "check"}  # never fold for free
        if a in legal:
            return {"action": a}
        for alt in ("check", "call", "fold"):
            if alt in legal:
                return {"action": alt}
        return {"action": legal[0]}

    @staticmethod
    def _fallback(state: dict[str, Any]) -> dict[str, Any]:
        legal = state.get("legal", ["fold"])
        for a in ("check", "call", "fold"):
            if a in legal:
                return {"action": a}
        return {"action": legal[0]}
