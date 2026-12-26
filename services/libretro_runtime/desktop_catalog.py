"""Offline desktop builds for reviewed cartridge profiles.

Only the build, effective options and viewport policy carry over. Each Library
selection needs fresh content, edition, admission, worker and run identities.
"""
import errno
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
from types import MappingProxyType

from services import file_guard as guard
from .cartridge_formats import check_cartridge
from .core_acquisition import CorePublicationError, _directory, _verify_bytes
from .core_profiles import CoreBuildPin, profile_for_route
from .desktop_link import Cartridge, CoreStatus
from .library_admission import CartridgeTemplate, canonical
from .models import Limits


_TEMPLATES = {
    'platform.nintendo.nes': '22fc189cdf877f4526def393138067186931ddf20aca1a9d4c5948927bd5ffe2',
    'platform.nintendo.nes@fixnes': '018d6b1882ebfb6f26a674954c9c6c34ddda2d3024f69fa0108b2efa1c679065',
    'platform.nintendo.nes@emux_nes': 'd7f06401a14b801da8eabd5b9996835437b932ba4ee52afc95ebcc7fb886014b',
    'platform.nintendo.nes@mesen2': '1b9fcd7aac73ef1facfb69e1daaef12fd81f9edd157f81c87e70e0480dc3cfd2',
    'platform.nintendo.nes@rustynes': '896c5d2152457d686fb9a6e218f15254cfc4d89c9f9da55e89f262d68c12a251',
    'platform.nintendo.nes@jgenesis': '82e58db4f728089bbf84a0a8117f68cbc1ba343a792bb04a4c52e124924d2a47',
    'platform.nintendo.nes@bnes': 'fe9fd3e17c43f75d4473e2da0d46d4b8383740b9686c6434c2865c845b51630f',
    'platform.nintendo.nes@mesen': '94f363116f8809650cf1f8a3805e28046b6321152e64918b9dffe813ff2741c1',
    'platform.nintendo.nes@nestopia': '26540fb353944c46c461b32d2f6528b5b12c865b053dd64471f467b030737b22',
    'platform.nintendo.nes@quicknes': '14f0ea1de35212ead14ebcf96c5bc97757e31c1abd45a3d153f48d23fc70ad72',
    'platform.nintendo.snes': 'ba4a21d55d77222e5077ab5d9cd9867cee07b68e93c7b20a05ccabc1f13a5575',
    'platform.nintendo.snes@mesen2': 'cceb55f13f3f7b57bb8a658ae7785390170ec8da15779a71c36389cefb502156',
    'platform.nintendo.snes@nside_sfc_balanced': '37be33113195377ba0f056b68a252e2bac4f728afc2b8f761bd4755d0915a936',
    'platform.nintendo.snes@higan_sfc': '9a4a8cacd5f5050b492c09b18fbbbdb9401efe7f021c64594ffa28b752a6e4a3',
    'platform.nintendo.snes@bsnes-jg': 'ecb37a5bab144c2ff737f3dac2d9a2d536ab45e4df08b723aed31043118a787d',
    'platform.nintendo.snes@jgenesis': '9e32524a9483a7cd39a0a16fd2fbc1925fc5c3da6ab528f10bc26adfd0d180e6',
    'platform.nintendo.snes@bsnes': 'cf754d04e03a9ddbc53b674d58be5964efa5a3ffeba2726082d7c0d96c2e49fa',
    'platform.nintendo.snes@bsnes_hd_beta': '5e75baad7a67ab910be53ca6f5295464929a4232469212055dd452dbf76b6d60',
    'platform.nintendo.snes@bsnes2014_performance': 'e55eaa35c7ce24a7357167c1a3f206089eba2a45f4e90fee89fa4734d87edbae',
    'platform.nintendo.snes@bsnes2014_balanced': '93da32aa176996b03caed635cf28c16ac81ed55ffb3d2c853c803b9eb20ba192',
    'platform.nintendo.snes@bsnes2014_accuracy': '7ab3d98456ea63c830e9ca68c114d5e0759cb549148f6ed2b14bddae2583b45f',
    'platform.nintendo.snes@bsnes_mercury_performance': 'a1dcd0dac7995f82008784b8c372720588eb8f7c22f23e7d3342e9a6875542ce',
    'platform.nintendo.snes@bsnes_mercury_balanced': '1d05feefde1c49dedd495d67347c99fa5556b32a34e4ffe5b429749e1ba47ef5',
    'platform.nintendo.snes@bsnes_mercury_accuracy': '77d34a3a339d6e39cce61366e85afb70213b5da62a3546af2ac8587f4c605abd',
    'platform.nintendo.snes@bsnes_cplusplus98': '83abe7bbc034fbf2b353f2c28e46879be0c991c54f53b7300efcde36698d7413',
    'platform.nintendo.snes@snes9x2005_plus': '655a4b9fc67c65f9cb6031cec07eec57ada965c4b6aaf2aa04907154afc163ab',
    'platform.nintendo.snes@mednafen_snes': '319def73f2a8bc7909a048ea925d1367373f8024eccc9ecf54c7f9a69d1ab72b',
    'platform.nintendo.snes@snes9x2002': 'c7376759330938759e2fdf9e00077c5f7a87c1ddb560e886cc23a565fd69c735',
    'platform.nintendo.snes@chimerasnes': '6d486e8bbde2c0011d830ebfe68363c96c2a846affc3e6d1293aeaa0803d0f3a',
    'platform.nintendo.snes@mesen-s': 'ce744512eede698bad710cc09587611cbe86f854daf72e25f3af55e7ff44f49b',
    'platform.nintendo.snes@snes9x2010': '5ec2faee1c23c5de395deeee4b1475284cbfa38077db640ca457c175c52b8335',
    'platform.nintendo.snes@snes9x2005': 'b4e2441739a284a091dc5ec6c1e09254e44ef3aa4ad40fa750d5e8eb6a630544',
    'platform.nintendo.snes@mednafen_supafaust': '66b88cb6403f7b25796823c5fe70aaa4ae03e210e1140dfd0db7dbedf7115041',
    'platform.sega.genesis': '5c7f93e4951183ac4acf9086dc239c4d8966aa1760ca98633bec73b83dda8532',
    'platform.sega.genesis@jgenesis': 'c40457f834797dc455a701434335237b9feaef1639977221b98e5b2274267241',
    'platform.sega.genesis@blastem': '07deed134d77cd43ae248734ad2938324fddf46f2ebaae3686d2f34c4a550cdd',
    'platform.sega.genesis@clownmdemu': '3b4c6de26f4cd4ae18e3c31c3b3dd400659ed7b4c3cb1fc30bbe2158fe35419c',
    'platform.sega.genesis@genesis_plus_gx_wide': '8b1b3e61dcd9737ec4b6d2932679ec944acfaa95d1f3985acc2dd5f0f06f7093',
    'platform.sega.genesis@picodrive': '5dac9e2b430f91689ae41f946a8196a9e93d15d2fdc4bae701d1d89120afc832',
    'platform.sega.master.system': '1038b9f4bb8b2fcf139fa2e2deddd240a964fe26f08e473852de84425ebd3dc2',
    'platform.sega.master.system@emux_sms': '04bc2173c439c1a56ed9671265eb4e5fb50fdf67f61e649cc2141b731c1dd763',
    'platform.sega.master.system@mesen2': 'afc5d749a97161da97f14a59510158ec3611f771325d4bffeb317ca97304e63b',
    'platform.sega.master.system@jgenesis': '4be7b5a6e44a5bf8713a5b9eb0dc70b7b5c9b0f41e85ce84f5c4b97a1537d6ac',
    'platform.sega.master.system@blastem': '77a06707d01bc72a6c42c04cee5535f90e96abaeb9f1c1a5f286fb8d78140ae3',
    'platform.sega.master.system@smsplus': '14fd10f542f689b798db0efe4004641fcbfa7779dae838fc4633777370b706eb',
    'platform.sega.master.system@genesis_plus_gx_wide': 'd96f52acf538c8cf1f282611926bd50321e4e643af9e484e559b4b73155f2721',
    'platform.sega.master.system@picodrive': '3860825e181a78b2b7d345cb5da0fc1436ff553ec53dea277f873aae4689d218',
    'platform.sega.master.system@gearsystem': 'b862acb15f08a269b7a806e3a6118825815857f050fabcf6bf0920a45eea9cf9',
    'platform.sega.game.gear': '290845bbb5eb4e14b31859a7a7f318c7ac1cf9620a192fc8090e7601bb434fb4',
    'platform.sega.game.gear@mesen2': '82e53af37cf73a8a579966c410cbce77b9f1ebf4510b9d643ace5fb38341336c',
    'platform.sega.game.gear@jgenesis': 'c2c5000f89ddf7a6f33b49b10de3d755371060b3270cd60924474bf680adc34b',
    'platform.sega.game.gear@blastem': '6640121551dd2aca2eaacf9ca307a127e3974efb8e35437894029e7bad7d0ff8',
    'platform.sega.game.gear@smsplus': 'f6ca5806b0840560a1c9549e2eb671312d2c1eeeb7c4c0ccdff6a24df556bdfe',
    'platform.sega.game.gear@genesis_plus_gx_wide': '03b478fb48000f3723d5ac4fc9a9768597614a963262b6e22049dde07af52014',
    'platform.sega.game.gear@picodrive': 'd9a860179321765b67c7674bb7526901cd981813f837b89bf04eb3e7aff1048b',
    'platform.sega.game.gear@gearsystem': '2aa429c7911d5de9793212806185ffa73b15f4b881526bc908fb71889d0631d7',
    'platform.sega.sg1000': '8437e673d45e342219e054a635e361f1b0efcbdaceb525e78c30483d3f45e045',
    'platform.sega.sg1000@picodrive': 'aff9ff86b80b7e54a2f95e1e75a4b58ee5129ecc8432f0524295b5fdec3aa5ae',
    'platform.sega.sg1000@bluemsx': '015f16935133a0b3cda39ea067306059a12460a1a1ce57ca8eae3c9b3ec1c7a2',
    'platform.sega.sg1000@jgenesis': 'bd1fbe7914ccaed1ada215c86eef6e249d185006a5c119b74f6164165c4ef2f6',
    'platform.sega.sg1000@blastem': 'a02eb1a43c218e4fe0aa245ea3536b95e0766c3ed9ab980f45d4a3754a75e764',
    'platform.sega.sg1000@genesis_plus_gx_wide': 'e4d750787f53b4b3223cd5b5d9232e6bf9eff9d6e5ba2a09fe1b4335539d2071',
    'platform.sega.sg1000@genesis_plus_gx': '80385ba5f14c82bf441bc6bb683430ab34e3d2f5075f03120749ea2b2174cc41',
    'platform.sega.sc3000': 'ea77df755aea1f93e7763030a22af29fbf1922650ded8d6534ea8546c113d8f3',
    'platform.sega.sc3000@picodrive': 'a0e8da01da9b31468ebb71d394648bd1cd0337df05d6ac6b570b42a87b6eb14f',
    'libretro.snk.neo.geo.pocket': 'ec2123ebfaf55751393f8536acf8204a79f4c69dc519f9cc2054a44eac8193d9',
    'libretro.snk.neo.geo.pocket@race': '2e50345b58ad9b49eb67dfe297313b844a8ef8c34e206fc96c2611a42a5ee733',
    'libretro.snk.neo.geo.pocket.color': '6be1925c09828425dc21abf0eae37c1ed52588d33f1ea45dea158a15c1b65a87',
    'libretro.snk.neo.geo.pocket.color@race': '8e1e724019e096376eb44a38e82f329dcd1654e7b951b3e2d3b49ab1cf33abdb',
    'platform.nintendo.n64': 'db71079c0b95f269cdaeb3282eb56ef0c3e071d1d3e6bacd0649d501a787dda9',
    'platform.nintendo.n64@mupen64plus_next': 'b9d0e89091cf7609fe6dba302036180ad488ab685286237f2396f104db834347',
    'platform.nintendo.ds': '03ed047be98f9e7df6e264bf33b885f97733a146aca865879d6e627fa53a258d',
    'platform.nintendo.ds@desmume2015': 'd510c483b56688b85745a9681611cb61b1110f1802a0af20e16c461204c930cb',
    'platform.nintendo.ds@desmume': 'd514cd3fbc106efcc8854e21481aa9082e20029e4cb7368c222f82b70364fafc',
    'platform.nintendo.ds@noods': 'b5eb2a04540231d0e1b80240b51cd7b30748ede112e2cfad5ba897e7032c8d69',
    'platform.nintendo.game.boy': 'a01ce561f188d29f9535885341667b6021970f2bb51dddc778f29ee5cbc1266e',
    'platform.nintendo.game.boy@fixgb': '1eb636fa4586bc188d66b2f4d0d61977ab6490bc3b6bf5589f393cfb01f092d2',
    'platform.nintendo.game.boy@emux_gb': '6b3fcc01c8f0c8f3d088bbf31e7e81e8b6e9aba9d244501a79e0da78b7b967df',
    'platform.nintendo.game.boy@mesen2': 'c79fa1d7f6e737ba4b1b393f88f88828e5c1706fa856463d9e81f23cfc3a5e53',
    'platform.nintendo.game.boy@boytacean': '8e32c882c6ce969459ff1bbc492a2832cce6599ec0abb6c3b4ab259947c6377e',
    'platform.nintendo.game.boy@irogb': '2140304b5c2226e0f962c830b57cf156ff6963b6774a80a06ef467790f455ce6',
    'platform.nintendo.game.boy@jgenesis': 'cd0348e3b1240e77196641bed518de457bc37807c0d0c350ea5b884c39176b01',
    'platform.nintendo.game.boy@doublecherrygb': 'cd66dc2ae2c5801e1389dc91163a5620fadc82de0ef7cc51a3335fade90d3049',
    'platform.nintendo.game.boy@mgba': 'a495a6cb9ec7208d07f3e83bb096a852c8828724f5b87587695e4cff2558f0c0',
    'platform.nintendo.game.boy@mesen-s': '265247fe980bf104250e096484aee39e2f20d2cb3788e7cbbc318585bcd846c7',
    'platform.nintendo.game.boy@skyemu': 'd0005819edfe03c461096c42c43a0ff4c99f116d6c5f4f629b1dc78d47c24937',
    'platform.nintendo.game.boy@tgbdual': '464bf8c6084f9e5968b8c84cbbb912d186ba72ad3adef617306f6c7e8b2b1d68',
    'platform.nintendo.game.boy@vbam': 'c119a235c17783143fdd154ba732dd3f5e5a8641a54ced8cb06259f59c625580',
    'platform.nintendo.game.boy@sameboy': '964472ffb3f9f9bcd49f35061a139a0b0bff8c9df5a2d74d4a0db268f5ffb128',
    'platform.nintendo.game.boy@gearboy': '6babece2ac86da611e731b053d94596200c7bc11a5be7a3ead1e24657e6eb000',
    'platform.nintendo.game.boy.color': '9716ce85f90ff1d3f176c323a809392e002e60406af54a58f6bb31253f7a8022',
    'platform.nintendo.game.boy.color@fixgb': '0d9f049dba338e6df4b1113a9e79db0d65f147a046c3505d8fbef97da4d18656',
    'platform.nintendo.game.boy.color@mesen2': '77e8e8eec476fac3d026b07ef0fe7b86ecc75611947c2ef5eb3752f21d6c181f',
    'platform.nintendo.game.boy.color@boytacean': '2e9cdd5495723fff6878eebde806a2ec91df3578915cf4d2273623e958dcfc19',
    'platform.nintendo.game.boy.color@irogb': '86ab0e49a37ab4e58e6137d0230622810fe5a7d0fc538991c2a7a81949f0c9f6',
    'platform.nintendo.game.boy.color@jgenesis': '4369c90a1538bc28cb7042fb3822cb2a31df818701a2e501eaed91f224b0048c',
    'platform.nintendo.game.boy.color@doublecherrygb': 'b1eba20a2e37a490e7fc5a838625126ca7ced4f9d4b7af93cfcd8bed2c3d70b5',
    'platform.nintendo.game.boy.color@mgba': '77b00c0da7988224291ddf6a7fafee8e83014e278a2986be6324ad2ca2dcd4e9',
    'platform.nintendo.game.boy.color@mesen-s': '92fca86a50a654af37ee431bbb690602307a8b9040e320bdd3d1ad4cecdee80c',
    'platform.nintendo.game.boy.color@skyemu': '3d91fa241869165020a7eb52aa51e9d0e19e76a8f8b042721d0a57f9be95fd0c',
    'platform.nintendo.game.boy.color@tgbdual': '2fcd555e3705bd9f34789a8aa039de802964aff993a48c76af6a963a083312aa',
    'platform.nintendo.game.boy.color@vbam': 'a2801cdd0f2e19ac41b8047df793278313793cbb6fde9015b9db98f56e8521ab',
    'platform.nintendo.game.boy.color@sameboy': '7c8d996f0b5fb293eae0846055e73df4b1f085cd4d296cb2bfb0cf652b07900c',
    'platform.nintendo.game.boy.color@gearboy': 'f52905784a7796df047c87a333c05b90a8fd41f2b9c61d5c3bc7530eb7a167af',
    'platform.nintendo.game.boy.advance': 'bd840c7238daf8df904b326da6b6ecf755302dc1b5f9167e5951c3fafa22bdf4',
    'platform.nintendo.game.boy.advance@mesen2': 'a241854519c92ae10588e2cfabf09f8ec3c42459ceaedc9cab9491c1debd48fc',
    'platform.nintendo.game.boy.advance@skyemu': '698076e964fef852ba2c114279ddb92b20f24b391487326efb55d01ed79f3b59',
    'platform.nintendo.game.boy.advance@meteor': '0981bc05911b63aeb0b756740a67366401383dd1b38b951bbd1bfec9e04f33ca',
    'platform.nintendo.game.boy.advance@gpsp': 'f4cfa0f75d88331599458337d589a66af62cb04641651869d8881132657afc68',
    'platform.nintendo.game.boy.advance@vbam': 'c9025dff2ddb68328771ba57092e1c80cf16f24c8bde8a9e51e9a091054c5ea2',
    'platform.nintendo.game.boy.advance@vba_next': '0ee32308c6cc42521da0bb6858bc1ab7a0a86e54e250fc8f73830e66e22d8161',
    'platform.nintendo.game.boy.advance@mednafen_gba': '4214026788ebc30bb98bc857024d4ab65883b6268104d565b3b974f585854dfb',
    'platform.atari.2600': '73499e79a6fd02891226e5ea088c20dfca4adf01d92ffd599954a51e4b43c5cd',
    'platform.atari.2600@tia': 'bd9264e67c1da2e67f5cd18c4b35c243e9ad07496440c16e9d1fdc66a17e570f',
    'platform.atari.2600@stella2023': 'f530c1c86df861607a7be554f77e023b0316c0f7739d1516cc4a4cb5102ad902',
    'platform.atari.2600@stella': '9ce93df909401ec05c38bc9e304436e203090400d2f68d1979fb9d72fdfdcd7c',
    'platform.atari.5200': '767aa523aa7316b168380dcba603520bb5ee3f0ec5f611af0a0fb1b379847415',
    'platform.atari.5200@atari800': 'e882184c9da4b4797167aeb15d91c48f4d70d548b978ff79e771b2adb7567fcd',
    'platform.atari.7800': '3e00263b12ebb358da96222a4669801430d839ce2fb291fc6edec669a3899a21',
    'platform.atari.lynx': '5348731575f8f1974996921986cb75938db154c3de18e7f56e17c075769dbdb3',
    'platform.atari.lynx@gearlynx': 'f9e6a6b83d465847bd16e0dfd36d1c74ddd280d05072984291170f6c9e6ea9d3',
    'platform.atari.lynx@holani': '6b63583ddfd037630f63238804de485298eb60326089acfe74ddf78a6e6ab06b',
    'platform.atari.lynx@mednafen_lynx': 'da4dc9c863b68e86723c47f3eea8008c61eefebb16809005076f0aea35c067ba',
    'platform.atari.8.bit.computers': 'f72f65726d27a9f3a8e629b1862ac9903ab13de7583b7fafdb014a7f70bb5b73',
    'libretro.amstrad.gx4000': '3939b20c7b4338fe2a6dc4902f3ee86388d1c21127fdd30f8029c38d06000184',
    'libretro.amstrad.cpc': 'ba4a04d6769fbbb68ea45e6eb3d1b0e0f9f750042564380d2cb280fad5001133',
    'libretro.microsoft.msx': '24cd3f2ffc0ad6faaf2d186eb7977213703d91165e98f45caa60e47bad810e7b',
    'libretro.microsoft.msx@fmsx': '3e033b343442186d12d8d383e97c5f4338344426a57fc5786492a55d39af0baf',
    'libretro.microsoft.msx2': 'e01d7b498765a13243c4213b91d31b792f9d7cda6d733ad89f792012b77150e8',
    'libretro.other.computers.thomson.mo.to': 'af43cb97a89258fd932346ee38f573b3569f500b5e18d6b1079d1573ef9569d5',
    'libretro.other.computers.videoton.tv.computer': 'a811f04965695373ff27857a40f56639e408891c646770aaf0bb93cdfd7c18e5',
    'libretro.commodore.commodore.64': '245f8135adffc86163c4c6653d235382928149abe1d2db3fda273a957a3cb07f',
    'libretro.commodore.commodore.64@vice_x64dtv': 'dd0a05c068d9586b225b46e7f77108d17d3a918a3504bf7ad54bc9182d64addc',
    'libretro.commodore.commodore.64@vice_x64sc': '7c81d49a84106a20d09673ae755eedc5a98d60110f6c5ec909da6596a5a42aaa',
    'libretro.commodore.commodore.64@vice_xscpu64': '7bb48e115e89f68363911d8f78c3e7e4ab2cb796230289e076361356d7322f49',
    'libretro.commodore.commodore.64@vice_x128': 'e1e84e8f1e6d5608add2bf2dc2f9dc520732cfa16536f9f52d0ca352c9b95bf5',
    'libretro.commodore.pet': '305f9554f8bac0b7ee9ab34d8476e04c2549dc563434510f4c52d471608ba270',
    'libretro.commodore.cbm.5x0': 'a895baf2ec8a4533275dac03750f96fae692b33f234aba95b5b1c14da47fdf51',
    'libretro.philips.p2000t': '5629035be70e381846d52d3b449e1863754868b1a19f654993f8b144be2c91d3',
    'libretro.sega.dreamcast.vmu': '8788b206c460dcb8b233230ce7d718dd958a9dc6bd7820214b31788e48e42463',
    'libretro.game.engines.lutro': '1bb2f068537832bf6f7f17fddbaca489ff844b2b5c5fdfbfc98ec3e49826adb1',
    'libretro.virtual.consoles.lowres.nx': '2bb5177904b56e05a598869219b8089f94c442ee4d508e4d5b961e4d0dd41ab2',
    'libretro.commodore.cbm.ii': 'b2d653a97e91fc359ff9397b1f35b167c2d67d6998dded6893a7585d0feab2c2',
    'platform.atari.st': '36461bd386d64c8d650ef9e2bb6aa898ceb0b5bf7958da6cbd7940db85585dfd',
    'platform.atari.st@hatari': '3753fe44302a72cd9176ef17af8918510d7d8d3dc4eabf43c69bf15bc072de9d',
    'platform.atari.st@hatari2014': 'eeb33d9f7a79de6125ad57b8455321b9207c5f356b018c1220fb36a1738b2742',
    'libretro.pc.dos': 'ebb8df47b242c4640f5d97efd682e0cf31a5c8d70489f226aa4f7283c7cd417b',
    'libretro.pc.dos@dosbox': '318355e8ad9aeb2ab70821c2de39503f79e409a2d6ffb812b2c31ea6659ab5d1',
    'libretro.commodore.amiga': 'a225dd082531e90393e225ea5dd046e9ffa6cf1e5fbcdafc0b812fd95df3b847',
    'libretro.commodore.amiga@puae2021': 'aece2db9ba2c30415616bc7a1593f6cc0ab73a9b4b73295a2d809edd99902f66',
    'libretro.commodore.plus.4': '86ac01d6bda04d5ccc7bad510bc14a63de833ec29b00d41fb3e2e51801f43408',
    'libretro.commodore.vic.20': '1c748c06d61d5a0b23d555b1674f770f2b9f9ecd39c755c59810ac97003c386a',
    'libretro.sony.playstation': 'f6ac5114dedb66797498586917d96598d5a2ed38bbf135be6520738d9700281b',
    'platform.atari.jaguar': '3878a7419f643d2bb36e4149a8febee7de29ff61ee69e716805def302ab138d0',
    'libretro.nec.pc.engine.turbografx.16': '543e69e9608755e4b0cb7eac1daa4cdd6a77a107c2b195073721675b8bbabab7',
    'libretro.nec.pc.engine.turbografx.16@mesen2': '519960115f6b8f64e281b0216f78e4c1cf0379b9f71dfc5a56e3074ea99c1170',
    'libretro.nec.pc.engine.turbografx.16@mednafen_supergrafx': '405b854a2b300b3f6f9357e97498759e7751e7fa131a7239b6d9c79e40e95b4d',
    'libretro.nec.pc.engine.turbografx.16@geargrafx': '21f39038507db7d8f03cbf34dd1ab945790e43cb56a6a80a6805d35f6eea906e',
    'libretro.nec.pc.engine.turbografx.16@mednafen_pce': '812384051a487ed748042cde5157245f732d19e4759fabcc5b54dd184194dfa0',
    'libretro.nec.supergrafx': '4723c7d4a6fb1801b218af64c6f19f9693ac2eb05e572a69b9337c4c47956d07',
    'libretro.nec.supergrafx@mesen2': '57b5e15c0c8bc2ac5095e5a5c03c6f6fb4896c2254c3506403fb2ca07040caf8',
    'libretro.nec.supergrafx@geargrafx': 'e95f2cb0b26ea2821be14e951f032e0074cd50a7b6d9604cdda6701a5dd1fc96',
    'libretro.nec.supergrafx@mednafen_pce': 'e5e7aeb2afa57cb988fe4c3f268ca3163f632e12d7d69f430aaf01f13facbf46',
    'libretro.bandai.wonderswan': '16a58745df1d78ad3a1af65359440d2fe0dfe52c57b771d781144117f302dd9c',
    'libretro.bandai.wonderswan@mesen2': '76136996b21c7baf7039826b3d72e07d368a268d1373b7c225c34740b52000d5',
    'libretro.bandai.wonderswan.color': 'c55b43b4d0eba4c905e0dc2936361fb73be3e6837f11585320d5ce53ce84530b',
    'libretro.bandai.wonderswan.color@mesen2': '0dd8f614c417e83195c36f70967383b244d00fdc422b0efd62bc7ddf61f6b218',
    'libretro.nintendo.virtual.boy': '9bb541745150912b568b629b6b1546b2e5a55470bf65f35aa56edc303c07d2e0',
    'libretro.sega.32x': 'f9f477b5290d87da4afcb61ad8231dd71bfe10c4ad4657671d1478a2ffd1d0ff',
    'libretro.other.handhelds.watara.supervision': '9a149f6d29304ff351291ad565b7649a449eb9321e641c7772eb37cc14efaf13',
    'libretro.other.handhelds.arduboy': '6cfbf67d431523bc435e36e34f87538d747de76613eb705a4a93b250f635ce95',
    'libretro.other.handhelds.arduboy@ardens': '0d4c88e92dd90a88f7fe53b039c569bc6326e965ebade06d2da22ecb52ac8c6d',
    'libretro.virtual.consoles.chip.8': 'c86be078a4102984bf157314c0644a27488d4229bac89e1a168bbfd1e0efc63f',
    'libretro.virtual.consoles.chip.8@emux_chip8': '1efc6374de6b353a05e249628f915d1a618c73ccd7705c613c3cd6b0505f2af0',
    'libretro.virtual.consoles.wasm.4': '4828e8ca51838cadf5e5fa626e7ef4b0897e3999690d00fa14b60a7cbca19955',
    'libretro.virtual.consoles.microw8': 'f202e7981ca4ed4f1adb6e5fa6102bc335fe9941ecabb85dbda062a8b035b185',
    'libretro.game.engines.puzzlescript': '9412a8c2394cae9a2998bd65131b6850d00865f68ad340d98afea1098f552233',
    'libretro.other.consoles.uzebox': '5b21eb50baf47dce778ad511e523283ade0bd2a8dfece515a157bf5c55c4a46b',
    'libretro.nintendo.pok.mon.mini': 'd26f6671b78dc3b15f14c12a6c80d798e02a0cfb3e917e861a8a9f89554069ba',
    'libretro.other.handhelds.mega.duck': '5d325ab2a2fb81c92b2a356f12e67c3451fd431cb4d40cf11893f80ced0ed2c2',
    'libretro.other.consoles.my.vision': '16ca5da7f6ba77f762bfeb785b96d3abdcaf2cb1397c51ec144073dfe7d344f4',
    'libretro.other.consoles.gametank': '60fd91d3e254adafffc5741300f349d501383fd08ac7e364505d1a7e0c116d7e',
    'libretro.virtual.consoles.pico.8': 'cb21687b7ac98c8ec827d81a82c8fa217bc8809cbc7d245e963031086973fee1',
    'libretro.sinclair.zx.spectrum': 'e8e236af829b660d855b3551cf8cc084478ef36d88f5297124580f2555c0c7f7',
    'libretro.sinclair.zx81': 'ddeab034b080fcda97e885d149a171a35cfd84351c38b00b0273d8e88866520e',
    'libretro.other.consoles.gce.vectrex': '39e868421af98bd665fdebf8033090c65ad5ac9bd2e54e35994fc585632e5a8d',
}
ROUTES = tuple(_TEMPLATES)
PLATFORMS = tuple(key for key in ROUTES if '@' not in key)
_CATALOG = Path(__file__).with_suffix('.json')
_CATALOG_BYTES = 512 * 1024  # Total on-disk size. Each request still has the smaller worker limit.


def template_digest(platform: str) -> str:
    """Return the independently pinned identity of this console's definition."""
    profile_for_route(platform)
    return _TEMPLATES[platform]


def _unique_fields(pairs):
    item = dict(pairs)
    if len(item) != len(pairs):
        raise ValueError('Duplicate field in the desktop core catalog.')
    return item


@lru_cache(maxsize=1)
def _templates_from_bytes(raw: bytes):
    """Decode one immutable snapshot per file revision, without caching by path or mtime."""
    try:
        rows = json.loads(raw, object_pairs_hook=_unique_fields)
        if type(rows) is not dict:
            raise ValueError('Unexpected desktop core catalog.')
        return MappingProxyType({key: canonical(value) for key, value in rows.items()})
    except (json.JSONDecodeError, RecursionError, UnicodeError, OverflowError) as error:
        raise ValueError('Malformed desktop core catalog.') from error


def _request(platform):
    profile = profile_for_route(platform)
    with _CATALOG.open('rb') as source:
        raw = source.read(_CATALOG_BYTES + 1)
    if len(raw) > _CATALOG_BYTES:
        raise ValueError('Oversized desktop core catalog.')
    catalog = _templates_from_bytes(raw)
    if catalog.keys() != _TEMPLATES.keys():
        raise ValueError('Unexpected desktop core catalog.')
    template = CartridgeTemplate.decode(catalog[platform], _TEMPLATES[platform])
    if template.request.platform_id != platform.partition('@')[0] or template.request.profile != profile:
        raise ValueError('Desktop core template is for another console.')
    return template.request


def entry(platform: str) -> CoreBuildPin:
    """Return an exact approved pin. This has no core acquisition side effects."""
    return _request(platform).approved_build


def template_for(status: CoreStatus, cart: Cartridge) -> CartridgeTemplate:
    if type(status) is not CoreStatus or status.state != 'ready' or type(cart) is not Cartridge:
        raise ValueError('Select a cartridge for a ready managed core.')
    return selected_template(status.platform, status.build, cart)


def selected_template(route: str, build: CoreBuildPin, cart: Cartridge) -> CartridgeTemplate:
    request = _request(route)
    if (type(build) is not CoreBuildPin or build != request.approved_build
            or type(cart) is not Cartridge or type(cart.suffix) is not str
            or cart.suffix not in request.profile.content_suffixes or type(cart.data) is not bytes
            or not 0 < len(cart.data) <= Limits().rom_bytes):
        raise ValueError('Unexpected desktop build, cartridge format or size.')
    if request.profile.core_id == 'emux_chip8' and not 2 <= len(cart.data) <= 3584:
        raise ValueError('Emux supports classic CHIP-8 programs up to 3584 bytes. Use JAXE for larger programs.')
    if request.profile.core_id in ('emux_nes', 'fixnes'):
        header = cart.data[:16]
        if (len(header) != 16 or header[:4] != b'NES\x1a' or header[4] not in (1, 2)
                or header[5] != 1 or header[6] & 0xfc or header[7] or header[8] > 1
                or any(header[9:]) or len(cart.data) != 16 + 16384 * header[4] + 8192):
            raise ValueError('This core needs a standard NROM cartridge. Try FCEUmm for other NES games.')
    if request.profile.core_id == 'fixgb':
        data = cart.data
        if (len(data) < 0x150 or data[0x147] != 3 or data[0x149] != 2 or data[0x148] > 4
                or len(data) != 32768 << data[0x148]
                or (cart.suffix == '.gb' and data[0x143] == 0xc0)
                or (cart.suffix == '.gbc' and data[0x143] not in (0x80, 0xc0))):
            raise ValueError('fixGB needs an MBC1 battery cartridge with 8 KiB of save memory.')
    if request.profile.core_id == 'emux_gb':
        data = cart.data
        if (len(data) < 0x150 or (data[0x143] & 0xc0) == 0xc0 or data[0x147] != 3
                or data[0x149] != 2 or data[0x148] > 4 or len(data) != 32768 << data[0x148]):
            raise ValueError('Emux needs a Game Boy MBC1 battery cartridge with 8 KiB of save memory.')
    if request.profile.core_id == 'emux_sms':
        length = len(cart.data)
        header = cart.data[min(length, 32768)-16:min(length, 32768)]
        if (not 8192 <= length <= 4194304 or length & (length - 1)
                or header[:8] != b'TMR SEGA' or header[-1] >> 4 not in (3, 4)):
            raise ValueError('Emux needs a standard Master System header. Try Genesis Plus GX for other cartridges.')
    if request.profile.core_id in ('higan_sfc', 'nside_sfc_balanced'):
        from .core_profiles import standard_lorom_save_size
        standard_lorom_save_size(cart.data, len(cart.data))
    if request.profile.core_id == 'jgenesis' and cart.suffix == '.nes':
        # This adapter's mapper 0 leaves the battery area as open bus.
        # Only admit the tested iNES MMC1 board with a standard RAM bank.
        header = cart.data[:16]
        if (len(header) != 16 or header[:4] != b'NES\x1a'
                or header[4] not in (2, 4, 8, 16) or header[5] not in (0, 1, 2, 4, 8, 16)
                or header[6] & 0xfc != 0x10 or header[7] or header[8] > 1
                or any(header[9:]) or len(cart.data) != 16 + 16384 * header[4] + 8192 * header[5]):
            raise ValueError('jgenesis supports standard MMC1 cartridges here. Choose FCEUmm for other NES games.')
    if request.profile.core_id in ('holani', 'gearlynx'):
        start = int.from_bytes(cart.data[2:4], 'big') - 10
        if cart.data[6:10] != b'BS93' or cart.data.startswith(b'LYNX') or start + len(cart.data) > 0xfc00:
            name = request.profile.library_name.capitalize()
            raise ValueError(f'{name} needs a BS93 program that fits in Lynx RAM. Choose Handy for a standard cartridge.')
    if request.profile.core_id == 'mednafen_lynx' and cart.data[6:10] != b'BS93':
        # Beetle needs a separate boot ROM for retail cartridges.
        raise ValueError('Beetle Lynx needs a BS93 program. Choose Handy for a standard cartridge.')
    if cart.suffix == '.prg':
        from .cartridge_formats import commodore_program
        bases = {'vice_xcbm5x0': 0x0003, 'vice_xcbm2': 0x10003, 'vice_xpet': 0x0401, 'vice_xvic': 0x1201, 'vice_xplus4': 0x1001}
        if commodore_program(cart.data) != bases.get(request.profile.core_id, 0x0801):
            raise ValueError('This PRG needs a different Commodore system.')
    elif request.profile.core_id == 'crocods':
        from .cartridge_formats import check_cpc_snapshot
        check_cpc_snapshot(cart.data)
    elif request.profile.core_id == 'sameduck':
        from .cartridge_formats import mega_duck_cartridge
        if not mega_duck_cartridge(cart.data[:512], len(cart.data)):
            raise ValueError('Choose a 32, 64, 128 or 256 KiB Mega Duck cartridge.')
    else:
        check_cartridge(cart.suffix, cart.data)
    # The DOS command interpreter needs an 8.3 filename. The private
    # name is fixed, never a string from the selected file or archive.
    stem = '/d1/content/game' if request.profile.core_id in ('dosbox_pure', 'dosbox') else '/d1/content/cartridge'
    selected = replace(request, content_path=stem + cart.suffix,
                       content_sha256=sha256(cart.data).hexdigest())
    return CartridgeTemplate(selected, cart.candidate_sha256, len(cart.data))


def verified_core(root: Path, platform: str) -> bytes:
    """Return the very bytes checked for admission, never a pathname to reopen."""
    pin = entry(platform).artifact
    with _directory(Path(root)) as directory:
        folder = guard.Directory(directory, root)
        with guard.regular(directory, pin.filename) as (source, item):
            if item.st_uid != os.geteuid() or item.st_mode & 0o022 or item.st_size != pin.size:
                raise ValueError('Installed desktop core has unsafe metadata or an unexpected size.')
            output = BytesIO()
            _verify_bytes(source, pin, output)
        folder.check()
        return output.getvalue()


def install_core(root: Path, platform: str, source: Path) -> Path:
    """Explicitly import one pinned local binary into the existing SDK directory."""
    root, path = Path(root), Path(source).absolute()
    pin = entry(platform).artifact
    with _directory(root) as directory:
        folder = guard.Directory(directory, root)
        if folder.info(pin.filename) is not None:
            raise FileExistsError(errno.EEXIST, 'Core already exists', pin.filename)
        with guard.directory(path.parent) as selected:
            before = selected.info(path.name)

            def check():
                selected.check()
                selected.verify(path.name, before)

            try:
                with folder.writer(pin.filename, expected=None, mode=0o600, prefix='.core-',
                                   digest=bytes.fromhex(pin.sha256), check=check) as pending:
                    with guard.regular(selected.fd, path.name, expected=before, single=False) as (stream, info):
                        if info.st_size != pin.size:
                            raise ValueError('Local core has an unexpected size.')
                        _verify_bytes(stream, pin, pending.stream)
            except guard.PublicationUncertain as error:
                raise CorePublicationError(error.errno, str(error), pin.filename) from error
    return root / pin.filename
