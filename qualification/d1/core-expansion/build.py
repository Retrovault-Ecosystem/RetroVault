"""Rebuild the optional Linux x86-64 cores offline. No fetch, install, or native loading.

Run as an ordinary user. Each input is a pinned git archive --format=tar of
the exact upstream commit. Every output root must be new. The build
can see the toolchain, an empty home and its own disposable workspace only.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tarfile

SOURCES = {
    "vemulator": ("vemulator-libretro", "27a062f6ae532e5028e4fb54f523cc689e78146a",
                  "ee639f2f30d1d8934e8c743fdfbaba188592c4275d18eba2cbcb0ff2b2dd9eeb"),
    "fixnes": ("fixNES", "72af6c6fd9d3b6c23d334ba7385b6a09225f2276",
               "e718e45237cf8d9f05231afdb245433c1bb3f9969537ac3851299de3af868c33"),
    "fixgb": ("fixGB", "c7865087b8c8126b8bc60fddb75b20efad992458",
              "c409d0016b573d46a09d9bed8b92e6876e69db6cc17883308ab162128eda0b7e"),
    "m2000": ("p2000t--M2000", "dd0e04b12526e79ffd4dec27ba8969f36a627e9d",
              "7bb23fcb542c4985aecee6691be55702461b05c139ba0ffdb305dcf686c758e8"),
    "emux_gb": ("emux", "3e558cb15157fcb1944846a845547d369605c963",
                "c6b62bcff010e9b7e771848bc8a3c2df5eed60d485a6844ffec104ec8ee595bd"),
    "emux_nes": ("emux", "3e558cb15157fcb1944846a845547d369605c963",
                 "c6b62bcff010e9b7e771848bc8a3c2df5eed60d485a6844ffec104ec8ee595bd"),
    "emux_chip8": ("emux", "3e558cb15157fcb1944846a845547d369605c963",
                   "c6b62bcff010e9b7e771848bc8a3c2df5eed60d485a6844ffec104ec8ee595bd"),
    "emux_sms": ("emux", "3e558cb15157fcb1944846a845547d369605c963",
                 "c6b62bcff010e9b7e771848bc8a3c2df5eed60d485a6844ffec104ec8ee595bd"),
    "fmsx": ("libretro--fmsx-libretro", "4de11755ce4f196ac1c8a7bb20bb4eccbc87a7d4",
              "60f0bac95d25623c710ebd73e9bf9346359161d364b789fd051c2057e1da2f53"),
    "gearlynx": ("drhelius--Gearlynx", "669d1271870eb6b81bd6eecf43b6e92cd4444b41",
                  "d6f60a10edf9bb4d1dc1f2fd67051de318ed1d6214e809c95a60081551b76988"),
    "mesen2": ("MesenCE", "355db60085898d413a5283b754295bc4419b4b69",
                "4e9cf05f943d9fc134c42d65669d8906c7cd31d7791909e115811b7de9e77118"),
    "hatari": ("libretro--hatari", "97182f74909036b99ac898f9fc6b6f420a6a7941",
                "cf1bd7bc06e3dee5eec5e1826d70c87c35b1c41b9f135054dd8254290fcccbc8"),
    "dosbox": ("libretro--dosbox-libretro", "becf28bd945b18b588a9995bf7e4bcfd814050a9",
                "4c7a0f74162f7665536a1e2eb898a6576afd94486d9e4fc749428564a9213bb0"),
    "hatari2014": ("libretro--hatari@hitari2014-mercurial", "ab55c3ed0e620c91e7f059a6d3fbef7acf9bfca8",
                    "f54c614c0cb061a07225892675571660d4f034793edab49f0348aae1182f07c7"),
    "puae2021": ("libretro--libretro-uae@2.6.1", "7cb57adb4b83f7d00c02c34f84a400afd4d0613e",
                  "1a4926c5c6fa2a5e7ea3dde820b7b47c8ac65014969205663b6d3e513971c32a"),
    "dosbox_pure": ("libretro--dosbox-pure", "e39497e7c2a32c67c26e6598dd14f6d58c384bfd",
                     "9a06ce929de7ab0af0162570e2bd39fe52233d89b1cf8b2d688cdc0d6c8ce75b"),
    "hatarib": ("bbbradsmith--hatariB", "793b4e009125c2549a27b6c63ef43d0d929b6494",
                 "c6cfede24b1dc66aba3ed7afd1d64c9a75f54b9ee2a86e023dccb551b71547b0"),
    "puae": ("libretro--libretro-uae", "cf9ae8b26fdb9a8c81f49cb4cc2345df9e758c53",
              "1d0c12ac69617bf2f81cdf3f097a73c6562f7d378f5e9a4548730f23006bb027"),
    "puzzlescript": ("libretro--libretro-puzzlescript", "3e1a7aceae449760c8188bc9a7357da0c31b3202",
                      "59e7db3313e5c3cdbb5678cab64ea4563de71644aa79ee8219c1d4fbef29279d"),
    "mupen64plus_next": ("mupen64plus-libretro-nx", "8623e490a8773fcb6c10f424cebbdb0ac44e88ea",
                          "f3b932c8c0ea4b06e60da073c71b770cedafc0ee12790bf310367214736e7110"),
    "desmume": ("desmume", "95b4d798731caa809125b6c3c11d17cc332ff6ef",
                 "cd0b8a73ad165a57ad3e9a07c108b23e66343e2e54e761426b09a0cbe9c55eb9"),
    "uw8": ("uw8-libretro", "1a64f4bde9662cb3dc04214d2b9f8ead19c85f0a",
            "d2218f1e66974ee202c4ca98d590b7e089369e2562bde8c8cc62709787c7df00"),
    "higan_sfc": ("libretro--higan", "d3f592013a27cb78f17d84f90a6be6cf6f6af1d1",
                   "0fcf9f3178f76a69a89b41d33a0e2aa75e9909be6a047b99e51413b387b8f8fb"),
    "nside_sfc_balanced": ("nSide", "5b2b5da3a9654d88b2e51fb7a1637808ac601a18",
                            "feb880daf2d43936cc50820c65cdaf8c5e0f035a109b74518356ece84fb723e6"),
    "ep128emu_core": ("ep128emu-core", "6af5d03de220e6effcd0ffcd99e0fb8e8c77cc9e",
                       "802d0fc738dd884f697c77850e379c83f2211be7ef76a18e81d4d2ac77e7f1b7"),
    "bluemsx": ("blueMSX-libretro", "75de53a3c851e1e951f09add6b59314cdf06b46b",
                 "571925a69f09f77a4d40de2e54ce38414b5472b8a5dfda6df724d0dfcdedd709"),
    "81": ("81-libretro", "23d3c04f6b0ad608a70a6a958aa2164952a35444",
            "75afa41131bfe675cad83c32b9f6bafbfa55f85599529b10a0cd32fb7a46589e"),
    "vecx": ("libretro-vecx", "dccff5402a16d1ea7c112095a8e42632bf149506",
              "6ea50d35df0adee227294a7dc528c6184a529747a43658ad900e3dd8eb6c1298"),
    "fuse": ("fuse-libretro", "17dc5532aa29448a764a922a1b99f57d5e308dde",
              "83ea06618b95223e937062861954df5dd489b400721a962bf9f081e45af4c78e"),
    "crocods": ("libretro-crocods", "a9c63b29443715ae2add392010fca4eae7f93e67",
                 "da6a29ab5e1f1e70fed59c9ce8f3549b42178b6fb15f72c58261f54997cecd0b"),
    "pcsx_rearmed_interpreter": ("libretro--pcsx_rearmed", "e18c57469424764a191275868fa292da5899cb42",
                                  "517da393ba0e92a3f64b584e97067342cfa01409f077f08c035df47c32576672"),
    "theodore": ("Zlika--theodore", "83d1fab9b7443aaabb2fd62daafa056d81b6327b",
                  "2e306e43e231dbbfce08b142f41710acf4f57fcecaf6f43bd575b6d4b66cc443"),
    **{name: ("libretro--vice-libretro", "cd72607de795d70fee50b77b8ada053c7847ef55",
              "99598269673314e7d327906451561ce9727bdae5faa9b592631dc8ae23226857")
       for name in ("vice_x64", "vice_x64sc", "vice_xscpu64", "vice_x128",
                    "vice_x64dtv", "vice_xvic", "vice_xplus4",
                    "vice_xpet", "vice_xcbm5x0", "vice_xcbm2")},
    "lowresnx": ("timoinutilis--lowres-nx", "63d5988f74e1eea2ecd6ea0445a8ce260b0a9822",
                  "34d653b89f1a1eecdb624828f6616ef6d5ca584c61d53f2f03aa80333206b385"),
    "lutro": ("libretro--libretro-lutro", "7784e02033bf9d786ba55ea1fd33cb0c06fc66b4",
               "492d8ce5262a81de7f72270d72bc755f296c51ad5ad186a5fb97ac697d2c9018"),
    "fake08": ("jtothebell--fake-08", "814991a2571ad3970e386cef48f3b148aa1c27b9",
                "f1be59c63d61b171514a35209d0f539c228e7b34659f3099a6609519441cdace"),
    "boytacean": ("joamag--boytacean", "bb9daf24f18d96c1a0c7c01c6d47b504a11687ed",
                   "80a5be6e4f56525dd43363002edfbe2cc632f77decad90404ebef0075512bd94"),
    "rustynes": ("doublegate--RustyNES", "a0e4f95156aa429066bfd98a31c06cf64289a29e",
                  "a8582b5770c9c2386cce4dcca4c418a198f8df7f6882c8800650fc731e7088f9"),
    "holani": ("LLeny--holani-retro", "d0d79b4928e3d32695294142784c033ce7aeda9b",
                "2b279021b054d0100bf005d76a0b938dc2467497f43daf34d5b9d7827a572496"),
    "irogb": ("AlexSutila--IroGB", "430917297bbe5d5fdcbcc29aee7e03fc5b670fd9",
               "1c92a2602ac844278244c2abd06fbdc504486962cdbc7f96e83cacaf49b3d981"),
    "bsnes-jg": ("libretro--bsnes-jg", "85a51c2c92b404cc104767e4fec15f8c19abc16d",
                  "e41826ee921afc972da3642e556c2fc9aac32c398a5ce355fac43678296d2853"),
    "jgenesis": ("RobLoach--libretro-jgenesis", "d06e0fea915075fcf466e0ebcb824f3c763054d3",
                  "d972eb578e687b3c29e68275fb377ad52bd8771400d5797eedb84d3a15c32b9c"),
    "noods": ("jonian--libretro-noods", "9a2665306927ede64f4b5c109df79f4015607dbc",
              "536ce72974abf5324a518697df35e9a7eaa7ccf1ebb9bfd181b6e44f14d2311f"),
    "parallel_n64": ("parallel-n64", "df52ac47ba39cc9708ce493cd046950d8a51c886",
                      "3c15e3cc326edd58cfb41051541db7992a749facce3b04106a7c97e53db969db"),
    "skyemu": ("skylersaleh--SkyEmu", "e339dc73ef72f2a941c2d75b288ef90c47ecbcbf",
                "cbd969a48adcf347b96a2d15464434d2dfa1c7a23d63d049e0d42af523bd9a27"),
    "tia": ("warmenhoven--tia", "6ae5bf998fe7a7842294089db17fc86fd73db1f0",
             "687b33f6e115db93f941c2bd47bc0f7c9f25f31767090a769d658a8e16b8eb79"),
    "meteor": ("meteor-libretro", "9ea6c358eae6acd1a346647d96b832ccaffad0aa",
                "52290bebe80cbd5825e84fe11972311ceaee5ba14bfd209cab81fc4d40ea99e6"),
    "gametank": ("SundownerSport--gametank-libretro", "b9d0436ba70786912e9ef2dda9b3b3ee8e1c3c13",
                  "bd6878277563717a6655903850f44d8127e0504a1621b776289db8297fece489"),
    "melonds": ("melonDS", "4081e8358e66f1ea11879560be6b813dfeaab75a",
                 "5757a41f3221fd9221e11a7083456cc1f1b88e8e37ccd4933578a2e9140932f1"),
    "ardens": ("tiberiusbrown--Ardens", "5653e15d75e61ce748699bd8f3283deac52c829f",
                "c0f666a9ac5fe669aff60c7a4789773d484d8239f41d85fbf82980aad4d2245d"),
    "bsnes_hd_beta": ("DerKoun--bsnes-hd", "fc26b25ea236f0f877f0265d2a2c37dfd93dfde9",
                       "0838abd1fb67adcb51f5eda0275fd603cd3c500de78f1feb7acc42883e0ed6be"),
    "desmume2015": ("desmume2015", "422b688009ccb9f2917c086a8fe79c8cecb030ae",
                     "877f97e81213513de21838abaec816cb6986e55b155cbcab2705579feee6ced9"),
    "bsnes": ("bsnes-libretro", "f9344df74b3a6de49996cd4841038443ef595502",
               "845b7f9ce125ca5e69e812d2fad2b1ab74e5267f861eef3b408703fc3cbf16c0"),
    "stella2023": ("stella2023", "ba52c43b9eda950eb0c0eec69cda9b17dee8c39b",
                    "aa9ee1fd0fc1129dd1a3ad44018bc7d4d689374019679608be8351f92bdd2b45"),
    "doublecherrygb": ("TimOelrichs--doublecherryGB-libretro", "6be19af844e7d443aeaeae5bde9bb5d8714fa4f8",
                        "4389eca38448024f2737dc88c6e252e3896fb2d5aa2c490ce9bf261c3d755bcf"),
    "gpsp": ("gpsp", "6d362f608b1ea758062c8a0720f921946229ecf6",
              "238387a318d54ee776c58c75fde9da4625ba8865b13f7990889de4e8fde03104"),
    "tgbdual": ("tgbdual-libretro", "0392c9c469e653205e471114c7949c07c83bfce9",
                 "0d816209c467d3ffc2bdaf33371f5e9ae0499ea9384db3abaa77b05adb857570"),
    "jollycv": ("jollycv", "2790d59c7194d29e83f8603ffd7e9da17f11575e",
                 "fe018eba99883d9de2bf1146582b151ea0beb625e16722466ae26b8feea68690"),
    "bnes": ("bnes-libretro", "8e26e89a93bef8eb8992d1921b539dce1792660a",
              "126cef283371a467d7ab1001d2e2eaccd3228adefcbe615422c442751273371e"),
    "snes9x2005_plus": ("snes9x2005", "a79dfe9047e7fec58808aefe48ad2bf499c7af11",
                         "c7bb0ef1e72fec3b4cfc65fdb97528904f45107c0c66c2fbca0f90870f820204"),
    "mednafen_snes": ("beetle-bsnes-libretro", "5f05e4c785e936c928ac468e129c55b6f08592cb",
                       "a5d37d9e4bd7f68860cae5f2c9f8782ecd45fd3360da82056147b12d3cbc3672"),
    "bsnes_cplusplus98": ("bsnes-libretro-cplusplus98", "baec09aa4796b7575aba1c1ae7335f493c2216af",
                           "1f55f59ba95209a01a66eedab09b2e5c89bc11d019df84c63c6874dc974b44c9"),
    "bsnes2014_performance": ("bsnes2014", "3c1394e042ee444c8248e1b9210e14ea55e836e9",
                               "bc04921d4d6eaaf64562ed50edc5c6dd16bdb6cb0f9e993ca140595abc0e66d2"),
    "bsnes2014_balanced": ("bsnes2014", "3c1394e042ee444c8248e1b9210e14ea55e836e9",
                            "bc04921d4d6eaaf64562ed50edc5c6dd16bdb6cb0f9e993ca140595abc0e66d2"),
    "bsnes2014_accuracy": ("bsnes2014", "3c1394e042ee444c8248e1b9210e14ea55e836e9",
                            "bc04921d4d6eaaf64562ed50edc5c6dd16bdb6cb0f9e993ca140595abc0e66d2"),
    "bsnes_mercury_performance": ("bsnes-mercury", "79d7f9de218b6ffa65a80bbdc5828532bc239232",
                                   "8901c2cbcf8a1a8b3b772060fe865cb57fcee9f59e3f6bc82055a39e495f6b95"),
    "bsnes_mercury_balanced": ("bsnes-mercury", "79d7f9de218b6ffa65a80bbdc5828532bc239232",
                                "8901c2cbcf8a1a8b3b772060fe865cb57fcee9f59e3f6bc82055a39e495f6b95"),
    "bsnes_mercury_accuracy": ("bsnes-mercury", "79d7f9de218b6ffa65a80bbdc5828532bc239232",
                                "8901c2cbcf8a1a8b3b772060fe865cb57fcee9f59e3f6bc82055a39e495f6b95"),
    "clownmdemu": ("Clownacy--clownmdemu-libretro", "a4e557c73258e890fd94542d88c6249d8d98ed75",
                   "2605749dd440e58d662ca18bd4f5bebcced273807cdc794f1bfec521dcf5f673"),
    "blastem": ("libretro--blastem", "b910633a2564a167939891c1c66b8b8de0c6f22f",
                "f6a6136ce37c7cd12e1783c5f5a991ce978a61481fad7a4d3a45ded311208e9c"),
    "race": ("RACE", "c660d9ab5aafb47aefff90182ca90d319ad9b077",
              "d1c9c725ed2bf13b68ccc73a23b57b17ff9e23b6c0d8cf7dd9b0c345c0d69576"),
    "sameboy": ("SameBoy", "aa158a889a48b538a0302873704a34577c8eb67d",
                 "f8b2996dfd7c0778e55b96d2abd2cdeb1887e979f42a3cc98874fdc51f16038c"),
    "sameduck": ("sameduck", "040e19c379f00dae10afe0eb0c1b2b019b985bbe",
                  "9931f0203fcc07515f5ed0c87a25e6761625c769951abdbb3bcd459f11ad8c98"),
    "snes9x2002": ("snes9x2002", "42779d0fae5da7cb66a5fef21f504a079078d91a",
                    "f8793193e3f81f7172d4472ec481f98fb42e9edf1dab4c5f749181d59a949def"),
    "vba_next": ("vba-next", "3368846492beb2632d8d6b013582abb3b720689e",
                  "9f04f9f40ae5351811e3ccdd5257d1ad0823569d31cb0a7ada607cf7a556c58f"),
    "vbam": ("vbam-libretro", "115defb3a318258ab84746d45258a1aec19d0b4b",
              "088b6f508c83f8ac8c3dc943d9ffce77f210456005e0fab2abdf78e589889fbf"),
    "mesen": ("Mesen", "db07fcfce64cb09e95b4c61bff39d94c457eeddb",
               "ded54c8b41e618720566075f90f057259b1f0a28887b85006262eca359dc18fd"),
    "mesen-s": ("Mesen-S", "9e4fdeb9b336470bc96beb8765b2e79c86a2da1e",
                 "91ce9f1273366af1302a90a7bcb1219d46b337f31d30bd79d942075027986d81"),
    "chimerasnes": ("jamsilva--chimerasnes", "04c57c2902c25f36ae5a5d9c57aff851a772c868",
                     "fbf6b6f2ef9b026438f6e0024902688f5419aed6d1b675618ba750bee0b1109f"),
    "stella": ("stella-emu--stella", "8842b8846e5266de47fadb054be8aa1ccf1b921c",
                "53c5b4c1c93c7d8fc0df270301803d1a7b98d0179b56b8f90c618a6c6b63f26a"),
    "smsplus": ("smsplus-gx", "ebb3fe198834b655162aed6a58cba270ff3de508",
                 "6b9951b2ed654827a6df0c216c66bb3fc8e6fee2627b563cdfe4c0c130e5e81c"),
    "genesis_plus_gx_wide": ("Genesis-Plus-GX-Wide", "b7ad005431f5f0b55e559f6d598d1ed2479bf13b",
                              "1d4e0affb346e5da9a26df8de12ae885b47216180d167f8c23c5471bd9258bf5"),
    "nestopia": ("nestopia", "d071ee07c39b5501bb7de5122beae05e11649fc6",
                  "40eb26dd8816e5f094120421a24a43de674d6744dfea3d455047930b9f3ccf58"),
    "quicknes": ("QuickNES_Core", "26bb785c9deddb66a17717b21bb4e328f03ade32",
                  "38196f4a87e5997641c2550162394f8ca1ab83c38fda38dea427d999ffcf325a"),
    "snes9x2010": ("snes9x2010", "7ed573616f6d2048634d9408d73b201fe51c0cb7",
                    "02f0561e80180a6eb3e3011e71cd47171c8c5c431c4117d0e2230ab89ee7743f"),
    "snes9x2005": ("snes9x2005", "a79dfe9047e7fec58808aefe48ad2bf499c7af11",
                    "c7bb0ef1e72fec3b4cfc65fdb97528904f45107c0c66c2fbca0f90870f820204"),
    "mednafen_supafaust": ("supafaust", "642d1d1b6684aa7e306a02a89885f3f5456a5157",
                            "560b3c8d73b40ff4ccc3297d1c9d41c38f9e91b000ad72f362591448a1b4fc3d"),
    "mednafen_gba": ("beetle-gba-libretro", "b158166237b17253188cfdbe73a8a0b9fe4b3a8c",
                      "45357aa9ef0bb22ea15c4d52df02e86f0fba73ffd9bac6c8d71da1c48ec03843"),
    "mednafen_lynx": ("beetle-lynx-libretro", "fcdefcfb3c11d6d2e71be076a5d3df2e88ab73ed",
                       "0497f8bce7eb38ef0386ef01a014a8d4ac541070ff7e5596a1aaa343496c1e5c"),
    "mednafen_pce": ("beetle-pce-libretro", "974fe085a9842be2069afc95beaf469a90e9ae44",
                      "27e4c169d25bc7e7de3ab5ff6af0d2197a9ff0981cedbddeada24abb2c48f3a8"),
    "gearboy": ("drhelius--Gearboy", "c609e3382a3b39560c53d7454d47b8e66b7c5ebf",
                 "cd80eaab4682b43fa4c5863d1c4eecc71a52bb3cce0c84370f5e2836f3f3169d"),
    "geargrafx": ("drhelius--Geargrafx", "9e871983493275a77c56829a33d432d940e18f39",
                   "52873260427c2b92582555bdfb2e4a9f45b5c79e440c88c8ded8a29337887f85"),
    "virtualjaguar": ("virtualjaguar-libretro", "f0f6e0e0f82cecb9ec1157ec60a22492a23e7fcb",
                      "109defc2e24bccb8fdec61750ccd46b8ad436fd8b3fbe5895eac91dd1f59bd9a"),
    "cap32": ("libretro-cap32", "53ad3c3757fb8a7db1e77188248414be21ae20a0",
              "29af3c1b445d4ea0bc3bbcfd29a9da3c32fd39de7d08e6f030255a128610d781"),
    "atari800": ("libretro-atari800", "05debffb99f6c6dd51ba5206c08614bcda280762",
                 "8160d986e70749e80ad6b77477af8fc631b4a9b0aba4268ddc1aed524482748b"),
    "pokemini": ("PokeMini", "132111b76343559860532a1ccc094f93f1ed5650",
                 "405bcd772f14d074e1861cf483ed8a4671615de884545de1d80426cd7815fcfb"),
    "uzem": ("libretro-uzem", "d991ee94547c8294abc1c4cb73d63116aa58b5bc",
             "0cbeab1d3b74352e31f0d0aac05e49ae905f81d750389d9df0d5fd75dde13ceb"),
    "mednafen_ngp": ("beetle-ngp-libretro", "a50d5ac288a81f2104ddf43195a4efdd15c72227",
                     "770f2de3017fc25d084bbc711c30ae7dca8d40ecc26fa6bf476e2d87cab6ee07"),
    "gearsystem": ("drhelius--Gearsystem", "68274737200a1a1af361c74a433731edc3bd6dad",
                   "3e9dd697ca7018645c6b2a060497bd7dd8a7822be17dc39350627a1b6271e5ca"),
    "a5200": ("a5200", "40c6f2f1ad4a3145b328d5baaf010fae6c7e752b",
              "3e86209ce56a51fc2626aad7d8bc774f9dfa963a6f1353f914d7d9725a658329"),
    "handy": ("libretro-handy", "bc55d462f0b2d6b073ea93dc552ebd73cec60fd1",
              "c5c169884c72d199904433a0abb276f4029f56fbafef37e5d352a4fd801f4650"),
    "gambatte": ("gambatte-libretro", "c0d68b5558324305da54bd5d1a31af66c4b0bf5a",
                 "07e5e3a255fea7eca5106c63bc7a4a47e34a18eb5245ea700352f64041321b24"),
    "mgba": ("mgba", "0756cfb071bf1031b60777cfa02efa360a015c32",
             "c6b8f76576ab68088df40fa139f3fc7724f5e46cfdd539c77846a4e01555c975"),
    "stella2014": ("stella2014-libretro", "7d1361e407e63f29e52892655069e5fb4096e691",
                   "c724e2ffd6f49e91e0540d5ebdbdcd993e381f25c09031dfad7e309c206bbfdc"),
    "prosystem": ("prosystem-libretro", "8a88014287c7a01cd568067e5a557d0a2b2a051f",
                  "e5829d390da386883a4326080e3ef75f8174fb1299b41e0442d0bfcc343e12c7"),
    "mednafen_pce_fast": ("beetle-pce-fast-libretro", "2e08e70fdb558ad865b738d48ffab5b03c4716e7",
                          "799c53a345135435d520c75475c7936bad13049db7952956c9d5beecce7eeb19"),
    "mednafen_supergrafx": ("beetle-supergrafx-libretro", "9c11dcd213a79d57d2c86313971631af801f2cdc",
                            "8179cc6bf0781657cfb7d37dc113dcfd454fbb24a59033b8569a23064578aede"),
    "mednafen_wswan": ("beetle-wswan-libretro", "4b01295838ea89e3f1355bbe4cb5cf98aa6108cd",
                       "dab28334e1f5fdb5cd1cfcca462688267a72c52460d5f9cde2f3f1fda0d380b1"),
    "mednafen_vb": ("beetle-vb-libretro", "3d8052cfee21bf3987545edc684c37f150155d4f",
                    "944d1b7bce4b629515ffcf64074462867a583c80a05e15089bbc313e9fb48ab8"),
    "potator": ("potator", "227c5f6f3ce74d32e9002ce24c1420288559a860",
                "1b9c6bf5b240ae90e84bd5aec88fc2e9ef419c2c89839bc337f09c3fc75f18a6"),
    "picodrive": ("picodrive", "dbdec263599e9aed2a845899ee7e2c32ee74ef0c",
                  "324cfd9315bd8040ec2325a6e10de11132f23a959fd62e04eb4efd577d9d3ca8"),
    "jaxe": ("kurtjd--jaxe", "c767afd785e01a15bcd575a2d93b737add82b675",
             "7fcff197dcc66e22da0aed2580d22170c70754302fc4305606fe33ada98db219"),
    "wasm4": ("Aduros--wasm4", "a79314df03c7c859239f81a3958152c09c3aeaf9",
              "84691f45cb882efcc95c91358a28c76f0f5e7685f6cc32848b3d60b1ae28289d"),
    "arduous": ("arduous", "831b83e67ad46e8c86b8165649ff81bc6fc6c157",
                "85d4282ec9dabdee84444dbb7e40ba47fa42f3c6346301b5e52e850324d4ce4e"),
}

# Only the referenced files from the three pinned upstream gitlinks are needed.
# There is no submodule fetch during compilation.
PICO_INPUTS = {
    "platform/libpicofe": ("irixxxx/libpicofe", "9ed5822606dd7ff20a782a882e8fd611cb53ba88",
                           "0668aa227ca94ab35c23bd117a682258eb22597ad4f798abc07d05240a52a331",
                           ("plat.h",)),
    "pico/sound/emu2413": ("digital-sound-antiques/emu2413", "a2dfc20ff507e4fd075cd325620bcea655e2c1f7",
                           "e02335041649994957d95e25fe68779bad1e212351abc1b7ea58349cd7057d8b",
                           ("emu2413.h", "emu2413.c")),
    "platform/common/dr_libs": ("mackron/dr_libs", "dd762b861ecadf5ddd5fb03e9ca1db6707b54fbb",
                                "6542f8eee4ffc56a64a3e37cef4957c96d056543f6382dff4b6f912bd521519b",
                                ("dr_mp3.h",)),
}
# Two different clowncommon revisions are referenced by the same source
# tree. Keep the exact gitlink at each path, including the nested CPU ports.
CLOWN_INPUTS = {
    'common': (
        'Clownacy/clownmdemu-frontend-common', '4309aea5abc27e82ec296759f190dab5e75c2cb2',
        'bc2d32e0c8d47dba8fd9631b18a791268b0fdbcd081ff1fe442039fd4ce7cd7e',
        ('unity.c', 'cd-reader.h', 'cd-reader.c', 'cheat.c', 'cheat.h', 'mixer.h'),
    ),
    'common/clowncd': (
        'Clownacy/clowncd', '0b0b562f1f0a00b87403e59db665512f788bb752',
        'e35d36f48db3eabe76042610452be093e111198abb9ecc86c34a272af0f8da04',
        ('source/', 'unity.c', 'libraries/dr_flac.h', 'libraries/dr_mp3.h',
         'libraries/dr_wav.h', 'libraries/stb_vorbis.c'),
    ),
    'common/clowncd/libraries/chd/libchdr': (
        'Clownacy/libchdr', '27fe0dd828710e4259f04e33aefd19acb512c80c',
        '970430bc768caa372bdcf7fd263075c5fad26e47517759926993127d373ccf1d',
        ('include/dr_libs/dr_flac.h',),
    ),
    'common/clowncd/libraries/clowncommon': (
        'Clownacy/clowncommon', '8edd476301737a61870fadf43a2dd634ce40cf09',
        '8d929c393aa0ecfd5d8c0067801fd93f3b510876a99db6393bd953fe71cc687f',
        ('clowncommon.h',),
    ),
    'common/clowncd/libraries/clownresampler': (
        'Clownacy/clownresampler', '916b7a7f8d9cf77d2910d9b36988bec07f25d4d3',
        '46e8868564d6cc6af31f71a3a5d7a27c0c75d0464298877372bb2f37f28bd862',
        ('clownresampler.c', 'clownresampler.h'),
    ),
    'common/core': (
        'Clownacy/clownmdemu', 'f6af78d392f0068f4fb5ac066a7df0c1fb081e48',
        'ce8cbf892be13c6f7b900455ded2bb7e376431cbc52d59b15ba44b3cdbbced94',
        ('source/', 'unity.c'),
    ),
    'common/core/libraries/clown68000': (
        'Clownacy/clown68000', 'd1fc5e36e47cf2e288d8eda4e82a1e500e8a0f92',
        'e3223f5bca7389df983f8136be7fbdc973e00465539a4d87b3e0dbf86776566a',
        ('source/',),
    ),
    'common/core/libraries/clown68000/libraries/clowncommon': (
        'Clownacy/clowncommon', 'db1bb0cfd4399e734687dd95b16183301bba828f',
        '47fe821af5f1f53df3cb59c713a5e6782ba88e0c9ca8767644766599afd754a8',
        ('clowncommon.h',),
    ),
    'common/core/libraries/clowncommon': (
        'Clownacy/clowncommon', 'db1bb0cfd4399e734687dd95b16183301bba828f',
        '47fe821af5f1f53df3cb59c713a5e6782ba88e0c9ca8767644766599afd754a8',
        ('clowncommon.h',),
    ),
    'common/core/libraries/clownz80': (
        'Clownacy/clownz80', '8217d3ff41dc180e10d38f9902ff13ba71000d61',
        '0463fc64a44174b221cb3225dc761802fb0c11cc3ea882bf23ac452f51a92602',
        ('source/', 'unity.c'),
    ),
    'common/core/libraries/clownz80/libraries/clowncommon': (
        'Clownacy/clowncommon', 'db1bb0cfd4399e734687dd95b16183301bba828f',
        '47fe821af5f1f53df3cb59c713a5e6782ba88e0c9ca8767644766599afd754a8',
        ('clowncommon.h',),
    ),
    'libretro-common': (
        'libretro/libretro-common', 'e9a4ccc4a6b05f136ef5358218a5a94ebeccb7cb',
        'ca5174a58c4d0c4f7916e755d46e100241bab7fd359a4a40fec2d8a6c610f377',
        ('include/libretro.h', 'include/retro_endianness.h', 'include/retro_inline.h'),
    ),
}
GITLINKS = {
    'emux_gb': {'sameboy': ('libretro/SameBoy', SOURCES['sameboy'][1], SOURCES['sameboy'][2],
                            ('BootROMs/prebuilt/dmg_boot.bin', 'LICENSE'))},
    'fmsx': {'cbios': ('libretro/blueMSX-libretro', SOURCES['bluemsx'][1], SOURCES['bluemsx'][2],
                       ('system/bluemsx/Machines/MSX - C-BIOS/cbios_main_msx1.rom',
                        'system/bluemsx/Machines/MSX - C-BIOS/cbios.txt'))},
    'dosbox': {'libretro/libretro-common': (
        'libretro/libretro-common', 'ae22debd425c33fe355ac2e51d9a140d7e8b3fa6',
        'ef3c2931e8392d91e6631b42b7defa1dc7084a965db1446196db8672f5131d8e', ('.',))},
    'hatari': {'system': ('bbbradsmith/hatariB', SOURCES['hatarib'][1],
                          SOURCES['hatarib'][2], ('emutos/etos192uk.h',))},
    'hatari2014': {'system': ('bbbradsmith/hatariB', SOURCES['hatarib'][1],
                              SOURCES['hatarib'][2], ('emutos/etos192uk.h',))},
    'hatarib': {'zlib': ('madler/zlib', '570720b0c24f9686c33f35a1b3165c1f568b96be',
                          '5582e80e92f676f92a95566369b82703ca47ba4325dc1273d5e53d8f12ec57e5', ('.',))},
    'puzzlescript': {
        'src/libretro': ('libretro/libretro-common', '76a3d54feb0ee0ce9d59b90aa24694f3782063d3',
                          'b238637038c6f1ba998a1ac5daf159bec3a94bfd5911b18d42407a0fd923d430',
                          ('include/libretro.h', 'include/retro_inline.h')),
        'src/quickjs-ng': ('quickjs-ng/quickjs', '670492dd342dace0bb7bd6fbfbde8f0bc5651224',
                           '75a2f8b23972f9417a776e84ffcf59518e5df5926dd399466e54034f4e7eb328', ('.',)),
    },
    # Reuse the pin above for the DS save-chip table only, preserving
    # melonDS's license notice. The emulator itself is DeSmuME.
    **{key: {'desmume/src/rv-geometry': (
        'libretro/melonDS', *SOURCES['melonds'][1:], ('src/ROMList.h',))}
       for key in ('desmume', 'desmume2015')},
    'theodore': {
        'src/libretro-common': ('libretro/libretro-common', '879c8d507b0b52e77e27d759239c2b5df1e26dfd',
                                '4a879a3f9e95d577592f300b6f5f677d3f5fbc4c89852669576f38b6fbe75af0', ('.',)),
    },
    'fake08': {
        'libs/z8lua': ('jtothebell/z8lua', 'e6928578d46b61fd5ea30cfcf547e855a30a0553',
                       'e5cd35543761b6adec4d2aee0936369e865324e24a322d37e5af491acfe844b1', ('.',)),
    },
    'ardens': {
        'deps/miniz': ('richgel999/miniz', 'ae07a3615925f252f54fecb84aee2e3cfd4f0676',
                       '1de5af5f2a1bfb5894169cebc17bfc187d50f62c8391bdce09d95b5777f95199',
                       ('miniz.c', 'miniz.h', 'miniz_common.h', 'miniz_tdef.c', 'miniz_tdef.h',
                        'miniz_tinfl.c', 'miniz_tinfl.h', 'miniz_zip.c', 'miniz_zip.h')),
    },
    'clownmdemu': CLOWN_INPUTS,
    'picodrive': PICO_INPUTS,
    'jaxe': {
        'src/deps/libretro-common': ('libretro/libretro-common', '996376e36d3f4f56eba202cb96230568628d2583',
                                     '93d87b21c4288622894d9b8138bee002de706d8a993d84e08b940fe2804a3fa9',
                                     ('include/libretro.h',)),
    },
    'uw8': {
        'wasm3': ('wasm3/wasm3', '772f8f4648fcba75f77f894a6050db121e7651a2',
                  'b323713ca5450225abab9f6cab378af47971f99d1ef9f80d4c18fb76c0d8a9c8',
                  ('source/',)),
    },
    'wasm4': {
        'runtimes/native/vendor/wasm3': ('wasm3/wasm3', 'd77cd814aa0bc68cb1df917580a6304d34cfb30b',
                                       'e0b89620a34b36ff357bb34bba2284b102632fe9db7f502e09d9317af32c402e',
                                       ('source/',)),
    },
    'arduous': {
        'simavr': ('buserror/simavr', 'e2023d1a5bfd448fb42df343ce56c1fc9637a794',
                   '8a671e592455e85a451068b23410a6ea318de0d8e41f9409f00427bec313e0f7',
                   ('simavr/', 'examples/parts/')),
    },
}
ENV = {"HOME": "/tmp", "PATH": "/usr/bin:/bin", "LANG": "C",
       "SOURCE_DATE_EPOCH": "1704067200", "TZ": "UTC", "GIT_CEILING_DIRECTORIES": "/",
       "LDFLAGS": "-Wl,-z,relro,-z,now,-z,noexecstack", "CFLAGS": "-fstack-protector-strong",
       "CXXFLAGS": "-fstack-protector-strong"}
EXPORTS = set(("init deinit api_version get_system_info get_system_av_info set_environment "
               "set_video_refresh set_audio_sample set_audio_sample_batch set_input_poll "
               "set_input_state set_controller_port_device reset run serialize_size serialize "
               "unserialize cheat_reset cheat_set load_game load_game_special unload_game "
               "get_region get_memory_data get_memory_size").split())


def digest(path):
    with path.open('rb') as stream:
        import hashlib
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def isolated(directory, command, output):
    args = ['/usr/bin/bwrap', '--unshare-all', '--unshare-user', '--disable-userns', '--cap-drop', 'ALL',
            '--new-session', '--die-with-parent', '--clearenv',
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/bin', '/bin',
            '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
            '--symlink', 'usr/sbin', '/sbin', '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp']
    for key, value in ENV.items():
        args.extend(['--setenv', key, value])
    args.extend(['--bind', directory, '/src', '--chdir', '/src', '--', *command])
    output.write((json.dumps(command)+'\n').encode())
    output.flush()
    result = subprocess.run(args, stdout=output, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            env={'PATH':ENV['PATH']}, timeout=240)
    output.write(f'\nExit {result.returncode}\n'.encode())
    result.check_returncode()


def commands(name, commit):
    make = ['/usr/bin/make', '-j4', 'platform=unix', 'CC=gcc', 'CXX=g++',
            'GIT_VERSION=' + commit[:10]]
    if name == 'vemulator':
        return [make + ['TARGET=vemulator_libretro.so', 'CXXFLAGS=-std=gnu++11 -O2 -fPIC '
                        '-fstack-protector-strong -fno-strict-aliasing -I. -Ilibretro-common/include',
                        'LDFLAGS=' + ENV['LDFLAGS'] + ' -lm']]
    if name == 'fixnes':
        return [make + ['-C', 'libretro', 'TARGET=../fixnes_libretro.so',
                        'CFLAGS=-std=gnu11 -O2 -fPIC -fcommon -fstack-protector-strong '
                        '-fno-strict-aliasing -D__LIBRETRO__ -DFAKE_STEREO=0 -DAUDIO_FLOAT=0 '
                        '-DAUDIO_LOWERFREQ=1 -DCOL_32BIT -DCOL_TEX_BSWAP',
                        'LDFLAGS=' + ENV['LDFLAGS'] + ' -lm -Wl,--no-undefined']]
    if name == 'fixgb':
        return [['/usr/bin/gcc', '-std=gnu11', '-O2', '-fPIC', '-shared', '-fcommon',
                 '-fno-strict-aliasing', '-fstack-protector-strong', '-I.', '-Ilibretro',
                 '-DAUDIO_FLOAT=0', '-D__LIBRETRO__', 'libretro/libretro.c', 'main.c',
                 'apu.c', 'cpu.c', 'input.c', 'mbc.c', 'mem.c', 'ppu.c', '-lm',
                 '-Wl,--version-script=libretro/link.T,--no-undefined', ENV['LDFLAGS'],
                 '-o', 'fixgb_libretro.so']]
    if name == 'm2000':
        return [make + ['-C', 'src/libretro', 'TARGET=../../m2000_libretro.so',
                        'LDFLAGS=' + ENV['LDFLAGS'] + ' -lm', '../../m2000_libretro.so']]
    if name in ('emux_sms', 'emux_chip8', 'emux_nes', 'emux_gb'):
        return [make + ['-C', 'libretro', '-f', 'Makefile.linux_x86_64',
                        f'MACHINE={name[5:]}', f'TARGET=../{name}_libretro.so',
                        'PLATCFLAGS=-m64 -fPIC -fno-strict-aliasing -fcommon -std=gnu11',
                        'PLATLDFLAGS=-m64 -shared -lm -Wl,--version-script=link.T,--no-undefined ' + ENV['LDFLAGS']]]
    if name == 'mesen2':
        return [make[:1] + ['-j10'] + make[2:] + [
            '-f', 'Makefile.libretro', 'HAVE_LTO=0', 'STATICLINK=false',
            'LDFLAGS=-Wl,--version-script=Libretro/link.T,--no-undefined,-z,now,-z,relro,-z,noexecstack',
            'libretro']]
    if name == 'hatari':
        return [['/usr/bin/cmake', '-S', '.', '-B', 'build', '-DCMAKE_BUILD_TYPE=Release',
                 '-DFETCHCONTENT_FULLY_DISCONNECTED=ON', '-DENABLE_HATARI=OFF', '-DENABLE_TOOLS=OFF',
                 '-DENABLE_LIBRETRO=ON', '-DENABLE_TRACING=OFF', '-DENABLE_DSP_EMU=OFF',
                 '-DCMAKE_SKIP_RPATH=ON', '-DCMAKE_POSITION_INDEPENDENT_CODE=ON',
                 '-DCMAKE_LIBRARY_OUTPUT_DIRECTORY=/src', '-DHAVE_UNIX_DOMAIN_SOCKETS=OFF',
                 '-DCMAKE_MODULE_LINKER_FLAGS=-Wl,-z,relro,-z,now,-z,noexecstack,--no-undefined',
                 *['-DCMAKE_DISABLE_FIND_PACKAGE_' + package + '=TRUE' for package in
                   ('ZLIB', 'LibArchive', 'Readline', 'PNG', 'X11', 'PortMidi', 'CapsImage', 'Udev', 'Capstone')]],
                ['/usr/bin/cmake', '--build', 'build', '--target', 'hatari_libretro', '-j4']]
    if name == 'dosbox':
        return [make + ['-C', 'libretro', 'TARGET=../dosbox_libretro.so']]
    if name == 'puzzlescript':
        return [make + ['PLATFORM_DEFINES=-DPZ_NO_THREADS']]
    if name == 'mupen64plus_next':
        return [make[:-1] + ['WITH_DYNAREC=', 'HAVE_THR_AL=1', 'LLE=1', 'GL_LIB=', 'CPUFLAGS=-DNO_ASM',
                            'CPUOPTS=-O2 -DNDEBUG -fsigned-char -fno-strict-aliasing -fvisibility=hidden -fcommon',
                            'HAVE_PARALLEL_RSP=0', 'HAVE_PARALLEL_RDP=0',
                            'GIT_VERSION=" ' + commit[:10] + '"']]
    if name == 'desmume':
        return [make[:-1] + ['-C', 'desmume/src/frontend/libretro', '-f', 'Makefile.libretro',
                            'DESMUME_OPENGL=0', 'DESMUME_OPENGL_CORE=0', 'DESMUME_JIT=0',
                            'DESMUME_JIT_ARM=0', 'GIT_VERSION=" ' + commit[:10] + '"',
                            'TARGET=../../../../desmume_libretro.so', 'LIBS=-lpthread']]
    if name == 'uw8':
        # Keep software bounds checks on both Wasm heaps.
        return [make + ['DEFINES=-DWASM_RT_MEMCHECK_SIGNAL_HANDLER=0 -DWASM_RT_SKIP_SIGNAL_RECOVERY=1']]
    if name == 'bluemsx':
        return [make + ['-f', 'Makefile.libretro']]
    if name == 'fmsx':
        # Keep Marat Fayzullin's fMSX source tree unchanged. The local
        # noncommercial build links an external C-BIOS reader. No export.
        return [['/usr/bin/gcc', '-O2', '-fPIC', '-c', 'rv_cbios.c', '-o', 'rv_cbios.o'],
                make + ['LDFLAGS=' + ENV['LDFLAGS'] + ' -Wl,--wrap=fopen rv_cbios.o']]
    if name == 'vecx':
        return [make + ['-f', 'Makefile.libretro', 'HAS_GPU=0']]
    if name == 'hatari2014':
        return [make + ['-f', 'Makefile.libretro']]
    if name == 'dosbox_pure':
        return [make + ['MAKE_CPUFLAGS=-fPIC -DDISABLE_DYNAREC=1',
                        'LDFLAGS=-shared -Wl,--gc-sections,-z,defs,-z,relro,-z,now,-z,noexecstack']]
    if name == 'hatarib':
        return [make + ['-f', 'makefile.zlib', 'PWD=/src'],
                make + ['COREDIR=.', 'COREFILE=hatarib_libretro', 'PWD=/src', 'WERROR=-Wall',
                        'SHORTHASH=' + commit[:10], 'CMAKEBUILDFLAGS=-j4',
                        # The nested build produces host-side table generators.
                        # Do not pass the core's -shared flag to these EXEs.
                        'CMAKE=env LDFLAGS=-Wl,-z,relro,-z,now,-z,noexecstack cmake',
                        'CMAKEFLAGS_EXTRA=-DCMAKE_POLICY_VERSION_MINIMUM=3.5 '
                        '-DCMAKE_DISABLE_FIND_PACKAGE_Udev=ON']]
    if name in ('fuse', 'crocods', '81', 'ep128emu_core', 'puae', 'puae2021'):
        return [make]
    if name == 'pcsx_rearmed_interpreter':
        return [make + ['-f', 'Makefile.libretro', 'DYNAREC=0', 'BUILTIN_GPU=peops',
                        'HAVE_CHD=0', 'HAVE_PHYSICAL_CDROM=0', 'NDRC_THREAD=0',
                        'USE_ASYNC_CDROM=0', 'USE_ASYNC_GPU=0', 'USE_ASYNC_SPU=0',
                        'USE_LIBRETRO_VFS=0', 'TARGET=pcsx_rearmed_interpreter_libretro.so']]
    if name == 'theodore':
        return [make]
    if name == 'fake08':
        return [make + ['-C', 'platform/libretro'],
                ['/usr/bin/cp', 'platform/libretro/fake08_libretro.so', 'fake08_libretro.so']]
    if name.startswith('vice_'):
        return [make + ['EMUTYPE=' + name[5:]]]
    if name == 'lowresnx':
        return [make + ['-C', 'platform/LibRetro', 'LIBS=-lm'],
                ['/usr/bin/cp', 'platform/LibRetro/lowresnx_libretro.so', 'lowresnx_libretro.so']]
    if name == 'lutro':
        # Copy out the linked artifact. Upstream creates its target with
        # ln from an intermediate directory.
        return [make + ['WANT_JIT=0', 'WANT_LUASOCKET=0'],
                ['/usr/bin/mkdir', 'rv-output'],
                ['/usr/bin/cp', 'lutro_libretro.so', 'rv-output/lutro_libretro.so']]
    if name in ('boytacean', 'rustynes', 'holani'):
        package, lib = {'boytacean': ('boytacean-libretro', 'boytacean_libretro'),
                        'rustynes': ('rustynes-libretro', 'rustynes'),
                        'holani': ('holani-retro', 'holani')}[name]
        cargo = ['/usr/bin/env', 'PATH=/src/tool/bin:/usr/bin:/bin', 'RUSTC=/src/tool/bin/rustc',
                 'CARGO_NET_OFFLINE=true', 'CARGO_HOME=/tmp/cargo', 'CARGO_INCREMENTAL=0',
                 'LIBCLANG_PATH=/usr/lib/llvm-21/lib/libclang-21.so.1', 'CLANG_PATH=/usr/bin/clang-21',
                 'CC=/usr/bin/gcc', 'CXX=/usr/bin/g++',
                 'RUSTFLAGS=-Clinker=/usr/bin/gcc -Ctarget-cpu=x86-64 -Clink-arg=-Wl,-z,relro,-z,now,-z,noexecstack',
                 '/src/tool/bin/cargo']
        if name == 'rustynes':
            # The upstream adapter catches Rust panics at the C boundary.
            cargo.insert(-1, 'CARGO_PROFILE_RELEASE_PANIC=unwind')
        return [
            cargo + ['tree', '--offline', '-p', package, '--edges', 'normal,build', '--depth', '0'],
            cargo + ['build', '--frozen', '--offline', '--lib', '--release', '-j4', '-p', package],
            ['/usr/bin/cp', f'target/release/lib{lib}.so', name+'_libretro.so'],
        ]
    if name in ('nside_sfc_balanced', 'higan_sfc'):
        port = 'higan' if name == 'higan_sfc' else 'nSide'
        return [['/usr/bin/mkdir', '-p', port + '/obj', port + '/out'],
                ['/usr/bin/make', '-C', port, '-j4', 'compiler=g++', 'platform=linux',
                 'target=libretro', 'binary=library'],
                ['/usr/bin/cp', port + '/out/' + name + '_libretro.so', name + '_libretro.so']]
    if name == 'bsnes-jg':
        return [['/usr/bin/make', '-C', 'libretro', '-j4', 'platform=unix', 'CC=gcc', 'CXX=g++',
                 'GIT_VERSION=' + commit[:10], 'LD=g++'],
                ['/usr/bin/cp', 'libretro/bsnes-jg_libretro.so', 'bsnes-jg_libretro.so']]
    if name == 'irogb':
        return [['/usr/bin/cmake', '-S', '.', '-B', 'build', '-DCMAKE_BUILD_TYPE=Release',
                 '-DCMAKE_SKIP_RPATH=ON', '-DCMAKE_C_COMPILER=/usr/bin/gcc',
                 '-DCMAKE_CXX_COMPILER=/usr/bin/g++', '-DBUILD_LIBRETRO=ON',
                 '-DCMAKE_LIBRARY_OUTPUT_DIRECTORY=/src', '-DFETCHCONTENT_FULLY_DISCONNECTED=ON'],
                ['/usr/bin/cmake', '--build', 'build', '--target', 'irogb_libretro', '-j4']]
    if name == 'jgenesis':
        return [
            ['/usr/bin/env', 'PATH=/src/tool/bin:/usr/bin:/bin', 'RUSTC=/src/tool/bin/rustc',
             'CARGO_NET_OFFLINE=true', 'CARGO_HOME=/tmp/cargo', 'CARGO_INCREMENTAL=0',
             'CC=/usr/bin/gcc', 'CXX=/usr/bin/g++',
             'RUSTFLAGS=-Clinker=/usr/bin/gcc -Ctarget-cpu=x86-64 -Clink-arg=-Wl,-z,relro,-z,now,-z,noexecstack',
             '/src/tool/bin/cargo', 'build', '--frozen', '--offline', '--lib', '--release', '-j4'],
            ['/usr/bin/cp', 'target/release/libjgenesis_libretro.so', 'jgenesis_libretro.so'],
        ]
    if name == 'parallel_n64':
        # Disable the dynamic recompiler and the GPU backends. The framebuffer
        # is produced entirely in software in the isolated worker.
        return [['/usr/bin/make', '-j4', 'platform=unix', 'CC=gcc', 'CXX=g++', 'WITH_DYNAREC=',
                 'CPUOPTS=-O2 -DNDEBUG', 'HAVE_OPENGL=0', 'HAVE_PARALLEL=0', 'HAVE_PARALLEL_RSP=0',
                 'HAVE_THR_AL=1', 'GIT_VERSION=" ' + commit[:10] + '"',
                 'LDFLAGS=-shared -fPIC -Wl,--version-script=libretro/link.T,--no-undefined,'
                 '-z,relro,-z,now,-z,noexecstack -lpthread -ldl -lm']]
    if name == 'noods':
        return [['/usr/bin/make', '-f', 'Makefile.libretro', '-j4', 'platform=unix', 'CXX=g++',
                 'GIT_VERSION=' + commit[:10], 'SHARED=-shared -Wl,--version-script=link.T,'
                 '--no-undefined,-z,relro,-z,now,-z,noexecstack']]
    if name == 'skyemu':
        # Build the unmodified upstream sources and a separate RetroVault
        # frontend object. No patches to the upstream source tree.
        cc = ['/usr/bin/gcc', '-std=gnu11', '-O2', '-fstack-protector-strong',
              '-fno-strict-aliasing', '-fwrapv', '-fPIC']
        return [[*cc, '-c', '-DGIT_COMMIT_HASH="' + commit[:10] + '"',
                 '-Dretro_set_environment=rv_bind_environment',
                 'src/libretro.c', 'src/shared.c', 'src/localization.c'],
                [*cc, '-shared', '-Isrc', '-o', 'skyemu_libretro.so',
                 'rv_frontend.c', 'libretro.o', 'shared.o', 'localization.o',
                 '-Wl,--no-undefined,-z,relro,-z,now,-z,noexecstack', '-lm']]
    if name == 'gametank':
        return [['/usr/bin/make', '-j4', 'platform=unix', 'CXX=g++',
                 'GIT_VERSION=' + commit[:10], 'LDFLAGS=-Wl,-z,relro,-z,now,-z,noexecstack']]
    if name == 'melonds':
        return [['/usr/bin/make', '-j4', 'platform=unix', 'DISABLE_OPENGL=1',
                 'JIT_ARCH=', 'HAVE_WIFI=0', 'HAVE_THREADS=0', 'CC=gcc', 'CXX=g++',
                 'GIT_VERSION=" ' + commit[:10] + '"',
                 'LDFLAGS=-Wl,-z,relro,-z,now,-z,noexecstack']]
    if name == 'ardens':
        return [['/usr/bin/cmake', '-S', '.', '-B', 'build', '-DCMAKE_BUILD_TYPE=Release',
                 '-DARDENS_ELF_DEBUG=OFF', '-DARDENS_DEBUGGER=OFF', '-DARDENS_LIBRETRO=ON',
                 '-DARDENS_PLAYER=OFF', '-DARDENS_FLASHCART=OFF', '-DCMAKE_SKIP_RPATH=ON'],
                ['/usr/bin/cmake', '--build', 'build', '--target', 'ardens_libretro', '-j4']]
    if name == 'bsnes_hd_beta':
        return [['/usr/bin/make', '-C', 'bsnes', 'all', '-j4', 'platform=linux', 'compiler=g++',
                 'local=false', 'target=libretro', 'openmp=false']]
    if name == 'desmume2015':
        return [['/usr/bin/make', '-C', 'desmume', '-f', 'Makefile.libretro', '-j4',
                 'platform=unix', 'TARGET=../desmume2015_libretro.so',
                 'DESMUME_JIT=0', 'DESMUME_JIT_ARM=0', 'HAVE_OPENGL=0',
                 'CC=gcc', 'CXX=g++', 'GIT_VERSION=" ' + commit[:10] + '"']]
    if name == 'clownmdemu':
        return [['/usr/bin/gcc', '-O2', '-std=gnu99', '-fPIC', '-shared', '-fstack-protector-strong',
                 '-Ilibretro-common/include', '-DCLOWNCD_NO_CHD', '-DGIT_VERSION=" '+commit[:10]+'"',
                 '-Wl,--no-undefined,--version-script=link.T,-z,relro,-z,now,-z,noexecstack',
                 '-o', 'clownmdemu_libretro.so', 'unity.c', '-lm']]
    if name == 'blastem':
        # Select the generated interpreter, including on x86-64.
        # The CPU generator walks sets. Pin the order in that process
        # only, so both clean builds emit the same C sources.
        return [['/usr/bin/make', '-f', 'Makefile.libretro', '-j4',
                 # Use the generic path for SH-2 as well. Otherwise
                 # sh2_util still refers to the omitted x86 JIT.
                 'platform=unix', 'ABI=generic', 'CC=gcc', 'CORE_ARGS=NEW_CORE=1 NOLTO=1',
                 'PYTHON=/usr/bin/env PYTHONHASHSEED=0 /usr/bin/python3.14 -S -B',
                 'LIBLDFLAGS=-Wl,--no-undefined,--version-script=link.T,-Bsymbolic,-z,relro,-z,now,-z,noexecstack']]
    if name in ('arduous', 'wasm4'):
        src = 'runtimes/native' if name == 'wasm4' else '.'
        flags = ['-DWASM_BACKEND=wasm3'] if name == 'wasm4' else ['-DWERROR=OFF']
        return [['/usr/bin/cmake', '-S', src, '-B', 'build', '-DCMAKE_BUILD_TYPE=Release',
                 '-DCMAKE_SKIP_RPATH=ON', '-DLIBRETRO=ON', *flags],
                ['/usr/bin/cmake', '--build', 'build', '--target', name+'_libretro', '-j4']]
    if name == 'mgba':
        return [['/usr/bin/cmake', '-S', '.', '-B', 'build', '-DCMAKE_BUILD_TYPE=Release',
                 '-DSKIP_LIBRARY=ON', '-DCMAKE_SKIP_RPATH=ON', '-DDISABLE_DEPS=ON', '-DBUILD_QT=OFF', '-DBUILD_SDL=OFF',
                 '-DBUILD_LIBRETRO=ON', '-DENABLE_SCRIPTING=OFF', '-DENABLE_DEBUGGERS=OFF',
                 '-DENABLE_GDB_STUB=OFF', '-DUSE_DISCORD_RPC=OFF', '-DBUILD_GL=OFF'],
                ['/usr/bin/cmake', '--build', 'build', '--target', 'mgba_libretro', '-j4']]
    alternate_makefile = ('gambatte', 'picodrive', 'jaxe', 'uzem', 'pokemini', 'smsplus',
                          'genesis_plus_gx_wide', 'vba_next')
    makefile = 'Makefile.libretro' if name in alternate_makefile else 'Makefile'
    cartridge_only = name.startswith('mednafen_') or name == 'genesis_plus_gx_wide'
    extra = ['HAVE_CHD=0', 'HAVE_CDROM=0', 'HAVE_OPENGL=0'] if cartridge_only else []
    if name == 'nestopia':
        extra = ['-C', 'libretro', 'TARGET=../nestopia_libretro.so']
    subprojects = {
        'meteor': 'libretro',
        'sameboy': 'libretro', 'sameduck': 'libretro', 'jollycv': 'libretro',
        'mesen': 'Libretro', 'mesen-s': 'Libretro',
        'stella': 'src/os/libretro', 'vbam': 'src/libretro',
        'stella2023': 'src/os/libretro',
    }
    if name in subprojects:
        folder = subprojects[name]
        output = '../' * len(folder.split('/')) + name + '_libretro.so'
        extra = ['-C', folder, 'TARGET=' + output]
    if name == 'potator':
        extra = ['-C', 'platform/libretro', 'TARGET=../../potator_libretro.so']
    if name == 'tia':
        extra = ['CORE_VERSION=' + commit[:10]]
    if name.startswith(('bsnes2014_', 'bsnes_mercury_')):
        extra = ['PROFILE=' + name.rsplit('_', 1)[1]]
    if name == 'bnes':
        extra = ['TARGET=bnes_libretro.so']
    if name == 'doublecherrygb':
        extra = ['TARGET=doublecherrygb_libretro.so']
    if name == 'snes9x2005_plus':
        extra = ['USE_BLARGG_APU=1']
    if name == 'gpsp':
        return [['/usr/bin/make', '-j4', 'platform=unix', 'CC=gcc', 'CXX=g++',
                 'GIT_VERSION=' + commit[:10], 'HAVE_NETWORK=0', 'HAVE_DYNAREC=0',
                 'HAVE_MMAP=0', 'LDFLAGS=-Wl,--no-undefined,-z,relro,-z,now,-z,noexecstack']]
    if name in ('gearsystem', 'gearboy', 'geargrafx', 'gearlynx'):
        # The Geargrafx Makefile strips every /src/ occurrence. Only strip
        # the leading source root, keeping nested libchdr/src/ and lzma/src/.
        paths = ['source_paths=$(patsubst /src/%,%,$(abspath $(1)))'] if name == 'geargrafx' else []
        return [['/usr/bin/make', '-C', 'platforms/libretro', '-j4', 'platform=unix', 'CC=gcc',
                 'CXX=g++', 'GIT_VERSION='+commit[:10], 'TARGET=../../'+name+'_libretro.so', *paths]]
    if name == 'a5200':
        # This Makefile resets LDFLAGS. Keep the original link flags as well.
        extra = ['SHARED=-shared -Wl,--no-undefined,--version-script=link.T,-z,relro,-z,now,-z,noexecstack']
    if name == 'picodrive':
        extra = ['use_libchdr=0', 'use_sh2drc=0', 'use_svpdrc=0', 'NO_ARM_ASM=1', 'use_cyclone=0',
                 'use_drz80=0', 'use_fame=1', 'use_cz80=1', 'GIT_REVISION=-'+commit[:10], 'PLATFORM_ZLIB=1']
    return [['/usr/bin/make', '-f', makefile, '-j4', 'platform=unix', 'HAVE_NETWORK=0', *extra,
             'CC=gcc', 'CXX=g++',
             'GIT_VERSION=" ' + commit[:10] + '"']]


def cherry_options(code):
    """Remove two repeated palette labels from this exact upstream table."""
    for palette in (b'Rustic GB', b'Slurry GB'):
        entry = b'{ "' + palette + b'", NULL },'
        require(code.count(entry) == 2 and code.count(b'\n' + entry) == 1,
                'Unexpected DoubleCherryGB palette list')
        code = code.replace(b'\n' + entry, b'')
    return code


def blastem_options(code):
    """Keep each default first, even in the gain tables with a repeated default."""
    loop = b'for (size_t j = 0; opt->values[j].value && len < (int)sizeof(descs[i]); j++)\n\t\t{'
    require(code.count(loop) == 1, 'Unexpected BlastEm legacy emitter')
    return code.replace(loop, loop + b'\n\t\t\tif (j && !strcmp(opt->values[0].value, opt->values[j].value)) continue;')


# ABI bridge for ports which only publish V2 definitions. Keep the desktop
# worker's strict SET_VARIABLES parser and its exact per-build choices. The
# frontend supplies no file, firmware, network or logging capabilities.
V2_FRONTEND = br'''#include <libretro.h>
#include <string.h>
#include <stdio.h>

void rv_bind_environment(retro_environment_t);
static retro_environment_t frontend;

static void rv_log(enum retro_log_level level, const char *fmt, ...) {
    /* Never evaluate a core-supplied printf string across a language ABI. */
    (void)fmt;
    if (level >= RETRO_LOG_ERROR) fputs("Libretro core reported an error.\n", stderr);
}

static bool register_v2(const struct retro_core_options_v2 *options) {
    if (!options || !options->definitions) return false;
    struct retro_variable rows[257] = {0};
    static char text[262144];
    size_t used = 0;
    const struct retro_core_option_v2_definition *d = options->definitions;
    size_t n = 0;
    for (; n < 256 && d[n].key; ++n) {
        rows[n].key = d[n].key;
        if (sizeof text - used < 4) return false;
        rows[n].value = text + used;
        memcpy(text + used, "v; ", 3);
        used += 3;
        size_t j = 0;
        for (; j < RETRO_NUM_CORE_OPTION_VALUES_MAX && d[n].values[j].value; ++j) {
            const char *value = d[n].values[j].value;
            size_t len = strnlen(value, 8193);
            if (!len || len > 8192 || memchr(value, '|', len)
                    || len + 1 > sizeof text - used) return false;
            memcpy(text + used, value, len);
            used += len;
            text[used++] = '|';
        }
        if (!j || j == RETRO_NUM_CORE_OPTION_VALUES_MAX) return false;
        text[used-1] = 0;
    }
    if (!n || d[n].key) return false;
    return frontend(RETRO_ENVIRONMENT_SET_VARIABLES, rows);
}

static bool bridge(unsigned command, void *data) {
    switch (command) {
    case RETRO_ENVIRONMENT_GET_LOG_INTERFACE:
        if (!data) return false;
        ((struct retro_log_callback *)data)->log = rv_log;
        return true;
    case RETRO_ENVIRONMENT_GET_LANGUAGE:
        if (!data) return false;
        *(unsigned *)data = RETRO_LANGUAGE_ENGLISH;
        return true;
    case RETRO_ENVIRONMENT_GET_AUDIO_VIDEO_ENABLE:
        if (!data) return false;
        *(int *)data = 3;
        return true;
    case RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL:
        if (data) register_v2(((struct retro_core_options_v2_intl *)data)->us);
        return false; /* no category UI */
    default:
        return frontend(command, data);
    }
}
void retro_set_environment(retro_environment_t cb) {
    frontend = cb;
    rv_bind_environment(bridge);
}
'''


def fmsx_cbios(directory):
    """Map only MSX1 to read-only C-BIOS 0.23. MSX2 uses blueMSX."""
    code = [
        '#define _GNU_SOURCE', '#include <stdio.h>', '#include <string.h>',
        'extern FILE *__real_fopen(const char *, const char *);',
        'FILE *__wrap_fopen(const char *name, const char *mode) {',
        'if (!strcmp(mode, "r") || !strcmp(mode, "rb")) {',
    ]
    data = (directory / 'cbios' / GITLINKS['fmsx']['cbios'][3][0]).read_bytes()
    require(len(data) == 32768, 'Unexpected C-BIOS firmware size')
    code.append('if (!strcmp(name, "MSX.ROM") || !strcmp(name, "/d1/system/MSX.ROM")) {')
    code.append('static const unsigned char image[] = {')
    for i in range(0, len(data), 32):
        code.append(','.join(map(str, data[i:i+32])) + ',')
    code.append('}; return fmemopen((void *)image, sizeof(image), "rb"); }')
    code.append('} return __real_fopen(name, mode); }')
    source = directory / 'rv_cbios.c'
    with source.open('x') as output:
        output.write('\n'.join(code) + '\n')
    return digest(source)


def embedded_cbios(directory):
    """Expose only the pinned cartridge machines to this read-only worker."""
    files = {
        'MSX - C-BIOS': ('config.ini', 'cbios_main_msx1.rom', 'cbios_logo_msx1.rom', 'cbios.txt'),
        'MSX2 - C-BIOS': ('config.ini', 'cbios_main_msx2.rom', 'cbios_logo_msx2.rom', 'cbios_sub.rom',
                          'cbios.txt'),
        'SEGA - SG-1000': ('config.ini',),
        'SEGA - SC-3000': ('config.ini',),
    }
    code = ['#define _GNU_SOURCE', '#include <stdio.h>', '#include <string.h>',
            'extern FILE *__real_fopen(const char *, const char *);',
            'FILE *__wrap_fopen(const char *name, const char *mode) {',
            'if (!strcmp(mode, "r") || !strcmp(mode, "rb")) {']
    for model, resources in files.items():
        for leaf in resources:
            relative = 'Machines/' + model + '/' + leaf
            data = (directory/'system/bluemsx'/relative).read_bytes()
            require(0 < len(data) <= 64 * 1024, 'Invalid embedded MSX input')
            code.extend(['if (!strcmp(name, "/d1/system/' + relative + '")) {',
                         'static const unsigned char resource[] = {'])
            for i in range(0, len(data), 32):
                code.append(','.join(map(str, data[i:i+32])) + ',')
            code.append('}; return fmemopen((void *)resource, sizeof(resource), "rb"); }')
    code.append('} return __real_fopen(name, mode); }')
    (directory/'rv_machines.c').write_text('\n'.join(code) + '\n')


# The upstream V0 branch passes a bare default string to SET_VARIABLES.
# Encode the full V2 definition table into bounded V0 strings, with the
# default first. The same adapter is used by the offline table reader.
HATARI_V0 = b'''static bool rv_options(retro_environment_t cb) {
    static char rows[CORE_OPTIONS_COUNT][2048];
    static struct retro_variable vars[CORE_OPTIONS_COUNT];
    for (size_t i = 0; i < CORE_OPTIONS_COUNT; ++i) {
        const struct retro_core_option_v2_definition *d = CORE_OPTION_DEF + i;
        if (!d->key) return cb(RETRO_ENVIRONMENT_SET_VARIABLES, vars);
        if (!d->default_value || !*d->default_value) return false;
        int n = snprintf(rows[i], sizeof rows[i], "ST; %s", d->default_value);
        if (n < 0 || (size_t)n >= sizeof rows[i]) return false;
        bool found = false;
        for (size_t j = 0; j < RETRO_NUM_CORE_OPTION_VALUES_MAX; ++j) {
            const char *value = d->values[j].value;
            if (!value) break;
            if (!strcmp(value, d->default_value)) { found = true; continue; }
            if (!*value || strchr(value, '|')) return false;
            /* The two keyboard repeat menus include four identical presets. */
            size_t k = 0;
            while (k < j && strcmp(d->values[k].value, value)) ++k;
            if (k != j) continue;
            size_t space = sizeof rows[i] - n;
            int count = snprintf(rows[i]+n, space, "|%s", value);
            if (count < 0 || (size_t)count >= space) return false;
            n += count;
        }
        if (!found) return false;
        vars[i].key = d->key;
        vars[i].value = rows[i];
    }
    return false;
}
'''


# DOSBox Pure's V0 wrapper stores pointers into a growing vector.
# Keep a fixed table for the lifetime of the isolated worker, with no
# scan of external MIDI assets or extension to the reviewed option set.
DOS_V0 = (HATARI_V0.replace(b'ST; %s', b'DOS; %s')
          .replace(b'CORE_OPTIONS_COUNT', b'DBP_Option::_OPTIONS_TOTAL')
          .replace(b'CORE_OPTION_DEF', b'option_defs'))


MESEN_V0 = b'''
    static retro_variable rows[257] = {};
    static std::string labels[256];
    size_t count = 0;
    for (const auto& option : option_defs) {
        if (!option.key) break;
        if (count >= 256 || !option.default_value) return;
        auto& label = labels[count];
        label = std::string("Mesen; ") + option.default_value;
        for (const auto& choice : option.values) {
            if (!choice.value) break;
            if (strcmp(choice.value, option.default_value))
                label += std::string("|") + choice.value;
        }
        rows[count++] = { option.key, label.c_str() };
    }
    env_cb(RETRO_ENVIRONMENT_SET_VARIABLES, rows);
'''


def legacy_screen_gap(code):
    """Remove repeated presets and a trailing empty stylus option."""
    preset = b'Screen Gap; 0|5|64|90|0|1|2|'
    pressure = b'|47|48|49|"'
    require(code.count(preset) == code.count(pressure) == 1, 'Legacy DS values changed')
    return code.replace(preset, b'Screen Gap; 0|1|2|').replace(pressure, b'|47|48|49"')


def vice_hotkeys(code):
    """Stop when the shifted hotkey table ends. Joystick keys are skipped."""
    old = b'if (j == 0) /* "---" unmapped */'
    require(code.count(old) == 1, 'Unexpected shifted key table')
    return code.replace(old,
        b'if (j > 0 && (j + hotkeys_skipped + 1 >= RETROK_LAST ||\n'
        b'                !retro_keys[j + hotkeys_skipped + 1].value[0])) break;\n'
        b'               ' + old)


def dosbox_single_program(directory, substitute):
    """DOSBox-X's DOS program never needs a host shell or device access."""
    # The upstream adapter also links unused desktop menus, Glide and
    # parallel/serial backends. Don't let these touch a host resource
    # even when called from a guest program. Keep the worker sandbox too.
    io = 'src/libs/passthroughio/passthroughio.cpp'
    raw = (directory / io).read_bytes()
    substitute(io, raw[raw.index(b'#include "passthroughio.h"'):], b'''#include "passthroughio.h"
bool initPassthroughIO() { return false; }
bool dropPrivileges() { return false; }
bool dropPrivilegesTemp() { return false; }
bool regainPrivileges() { return false; }
uint8_t inportb(uint16_t) { return UINT8_MAX; }
uint16_t inportw(uint16_t) { return UINT16_MAX; }
uint32_t inportd(uint16_t) { return UINT32_MAX; }
void outportb(uint16_t,uint8_t) {}
void outportw(uint16_t,uint16_t) {}
void outportd(uint16_t,uint32_t) {}
''')
    substitutes = {
        'system': 'int (const char*)',
        'popen': 'FILE* (const char*, const char*)',
        'execlp': 'int (const char*, const char*, ...)',
        'dlopen': 'void* (const char*, int)',
        'dlsym': 'void* (void*, const char*)',
        'dlclose': 'int (void*)',
        'socket': 'int (int, int, int)',
        'connect': 'int (int, const sockaddr*, socklen_t)',
        'accept': 'int (int, sockaddr*, socklen_t*)',
        'bind': 'int (int, const sockaddr*, socklen_t)',
        'listen': 'int (int, int)',
        'send': 'ssize_t (int, const void*, size_t, int)',
    }
    # Only the Unix linker in this pinned build sees these shims.
    flags = ' '.join('-Wl,--wrap=' + fn for fn in substitutes)
    definitions = ['#include <cstdio>', '#include <cerrno>', '#include <sys/socket.h>', 'extern "C" {']
    for fn, signature in substitutes.items():
        kind, params = signature.split(' ', 1)
        result = 'nullptr' if '*' in kind else '-1'
        definitions.append(f'{kind} __wrap_{fn}{params} {{ errno = EPERM; return {result}; }}')
    definitions.append('}')
    substitute('libretro/Makefile', b'LIBS += -lpthread -lm -ldl',
               b'LIBS += -lpthread -lm ' + flags.encode())
    port = 'libretro/libretro.cpp'
    # The bundled machine boots over several frames. Publish the initial
    # black buffer once before requesting any duplicates of that picture.
    initial = b'frame.assign((size_t)frame_w * frame_h, 0);'
    substitute(port, initial, initial + b'\n    frame_new = true;')
    # The upstream reader throws the entire CPU translation cache away
    # on restore. Do not serialize ~20 MiB of derived data (including
    # process-local pointers) twice per save. Preserve guest registers
    # and memory. Rebuild the host cache exactly as at initialization.
    paging = 'src/cpu/paging.cpp'
    source = (directory / paging).read_bytes()
    for action in (b'WRITE_POD', b'READ_POD'):
        start = source.index(action + b'( &paging.tlb.read,')
        end = source.index(action + b'( &paging.firstmb,', start)
        substitute(paging, source[start:end], b'')
    start = source.index(b'// reset all information', source.index(b'void POD_Load_CPU_Paging('))
    end = source.index(b'\n}', start)
    substitute(paging, source[start:end], b'PAGING_InitTLB();')
    # Never interpret the desktop port's older state layout as this one.
    substitute('src/misc/savestates.cpp', b"{'D','B','X','S','T','A','T','E'}",
               b"{'R','V','D','B','X','0','0','1'}")
    substitute(port, b'/* ---- core options: DOSBox-X settings, set when the content starts ---- */',
               '\n'.join(definitions).encode())
    # Keep DOSBox-pure's documented arrow, Ctrl, Alt, Shift, Space,
    # Enter, Escape, 1 and 2 controls in the keyboard-only profile.
    for old, new in [
            (b'JOYPAD_Y, RETROK_LCTRL', b'JOYPAD_Y, RETROK_LSHIFT'),
            (b'JOYPAD_L, RETROK_LALT', b'JOYPAD_L, RETROK_1'),
            (b'JOYPAD_R, RETROK_LSHIFT', b'JOYPAD_R, RETROK_2'),
            (b'pad_key(RETROK_KP_ENTER, now', b'pad_key(RETROK_LALT, now'),
            (b'pad_key(RETROK_BACKSPACE, now', b'pad_key(RETROK_LCTRL, now'),
            (b'"Joystick button 1 (or Enter)', b'"Alt'),
            (b'"Joystick button 2 (or Backspace)', b'"Ctrl'),
            (b'JOYPAD_Y, "Left Ctrl"', b'JOYPAD_Y, "Left Shift"'),
            (b'JOYPAD_L, "Left Alt"', b'JOYPAD_L, "1"'),
            (b'JOYPAD_R, "Left Shift"', b'JOYPAD_R, "2"')]:
        substitute(port, old, new)


def hatari_floppy(directory, substitute):
    """One ST floppy with a pinned open ROM and a bounded synchronous state."""
    port = 'src/retro/main_retro.c'
    raw = (directory / port).read_bytes()
    substitute('src/CMakeLists.txt', b'add_custom_target(hatari_libretro DEPENDS retro-hatari)',
               b'target_link_libraries(retro-hatari m)\n\tadd_custom_target(hatari_libretro DEPENDS retro-hatari)')
    substitute(port, raw[raw.index(b'static void Retro_LogFrontend'):raw.index(b'static void Retro_Log(')], b'')
    substitute(port, b'char tos_arg[] = "--tos";\n\tchar tos_path[FILENAME_MAX];\n\t', b'')
    start = raw.index(b'\t\tsnprintf(tos_path')
    end = raw.index(b'\t/* Apply run time options', start)
    substitute(port, raw[start:end], b'''\t}
    argv[1] = NULL;
    Main_Init(1, argv);

''')
    substitute('src/tos.c', b'static uint8_t *TOS_LoadImage(void)',
               b'#include "../system/emutos/etos192uk.h"\nstatic uint8_t *TOS_LoadImage(void)')
    substitute('src/tos.c',
               b'pTosFile = File_Read(ConfigureParams.Rom.szTosImageFileName, &nFileSize, pszTosNameExts);',
               b'nFileSize = etos192uk_len;\n\tpTosFile = malloc(nFileSize);\n'
               b'\tif (pTosFile) memcpy(pTosFile, etos192uk, nFileSize);')
    # Only the ST RGB monitor is offered. Allow 640x400 and borders, no
    # extended VDI desktop. The worker checks actual dimensions each frame.
    substitute(port, b'info->geometry.max_width = MAX_VDI_WIDTH;', b'info->geometry.max_width = 832;')
    substitute(port, b'info->geometry.max_height = MAX_VDI_HEIGHT;', b'info->geometry.max_height = 576;')
    substitute(port, b'Floppy_SetDiskFileName(0, path, NULL);\n\t\t\tFloppy_InsertDiskIntoDrive(0);',
               b'if (!Floppy_SetDiskFileName(0, path, NULL) || !Floppy_InsertDiskIntoDrive(0)) return false;')
    # The ST can redraw its display during initialization or a CPU reset.
    # Present once at the end of the active frame, after any resolution
    # change. Never hand a pointer to a prior allocation to the frontend.
    screen = 'src/retro/screen.c'
    substitute(screen, b'framebuffer = malloc(width * height * sizeof(*framebuffer));',
               b'framebuffer = calloc((size_t)width * height, sizeof(*framebuffer));')
    substitute(screen, b'environment_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &av_info);',
               b'extern bool rv_st_running;\n\tif (rv_st_running) environment_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &av_info);')
    substitute(screen, b'video_refresh_cb(pixels, width, height, pitch);', b'(void)pixels;')
    substitute(screen, b'video_refresh_cb(pixels, screen_width, screen_height,\n\t                 screen_width * 4);',
               b'(void)pixels;')
    substitute(screen, b'uint32_t Screen_GetGenConvWidth(void)', b'''void rv_st_present(void);
void rv_st_present(void)
{
    if (!framebuffer) {
        environment_cb(RETRO_ENVIRONMENT_SHUTDOWN, NULL);
        return;
    }
    int stride = screen_width * 4;
    uint32_t *pixels = Core_DrawOverlays(framebuffer, screen_width, screen_height, stride);
    video_refresh_cb(pixels, screen_width, screen_height, stride);
}
uint32_t Screen_GetGenConvWidth(void)''')
    substitute(port, b'RETRO_API void retro_run(void)\n{',
               b'bool rv_st_running;\nRETRO_API void retro_run(void)\n{\n\trv_st_running = true;')
    substitute(port, b'/* Note: video_refresh_cb is called in Screen_Draw() already! */',
               b'extern void rv_st_present(void);\n\trv_st_present();\n\trv_st_running = false;')
    # Sound_Reset primes the ring before START. Consume that padding,
    # never call the frontend outside of retro_run, including F8.
    substitute('src/retro/audio.c', b'if (bPlayingBuffer && nGeneratedSamples && audio_sample_batch_cb)',
               b'extern bool rv_st_running;\n'
               b'\tif (rv_st_running && bPlayingBuffer && nGeneratedSamples && audio_sample_batch_cb)')
    # The upstream port uses a temporary file under the system directory.
    # Keep all serialization in process. Reserve eight bytes for the length
    # and version, pad on write and check the exact byte count on read.
    # This ST-only profile has no Falcon nonvolatile memory. Keep the
    # default values and RTC, without seeking a host file at either end.
    substitute('src/falcon/nvram.c', b'if (!NvRam_Load())', b'')
    substitute('src/falcon/nvram.c', b'NvRam_Save();', b'')
    storage = 'src/memorySnapShot.c'
    body = (directory / storage).read_bytes()
    start = body.index(b'#if HAVE_LIBZ', body.index(b'#define SNAPSHOT_MAGIC'))
    end = body.index(b'static bool MemorySnapShot_OpenFile', start)
    substitute(storage, body[start:end], b'''
/* 1 MiB ST RAM, 2 MiB hardware and ROM, 720 KiB disk, sound ring
 * and device snapshots. Padding is zeroed and excluded from the read. */
#define RV_ST_SIZE (8u * 1024u * 1024u)
typedef const unsigned char *MSS_File;
static MSS_File CaptureFile;
static bool bCaptureSave, bCaptureError;
static char Temp_FileName[FILENAME_MAX];
static bool Temp_Confirm;
static size_t rv_pos, rv_end;
static unsigned char *rv_write;
static const unsigned char *rv_read;
static bool rv_closed;
static MSS_File MemorySnapShot_fopen(const char *file, const char *mode)
{
    if (CaptureFile || rv_closed || strcmp(file, "rv.state")) return NULL;
    if (rv_write && !strcmp(mode, "wb")) return rv_write;
    if (rv_read && !strcmp(mode, "rb")) return rv_read;
    return NULL;
}
static void MemorySnapShot_fclose(MSS_File f)
{
    if (f != CaptureFile) bCaptureError = true;
    rv_closed = true;
    CaptureFile = NULL;
}
static bool rv_room(MSS_File f, int n)
{
    return f && f == CaptureFile && !bCaptureError && n >= 0 && (size_t)n <= rv_end - rv_pos;
}
static int MemorySnapShot_fread(MSS_File f, char *p, int n)
{
    if (!rv_read || !rv_room(f, n)) return -1;
    if (n) memcpy(p, rv_read + rv_pos, n);
    rv_pos += (size_t)n;
    return n;
}
static int MemorySnapShot_fwrite(MSS_File f, const char *p, int n)
{
    if (!rv_write || !rv_room(f, n)) return -1;
    if (n) memcpy(rv_write + rv_pos, p, n);
    rv_pos += (size_t)n;
    return n;
}
static int MemorySnapShot_fseek(MSS_File f, int n)
{
    if (!rv_room(f, n)) return -1;
    rv_pos += (size_t)n;
    return 0;
}
bool rv_st_pending;
size_t rv_st_size(void);
bool rv_st_save(void *data, size_t length);
bool rv_st_restore(const void *data, size_t length);
size_t rv_st_size(void) { return RV_ST_SIZE; }
bool rv_st_save(void *data, size_t length)
{
    if (!data || length != RV_ST_SIZE || rv_write || rv_read || rv_st_pending) return false;
    memset(data, 0, length);
    rv_write = data;
    rv_pos = 8;
    rv_end = length;
    rv_closed = false;
    MemorySnapShot_Capture_Immediate("rv.state", false);
    rv_write = NULL;
    if (bCaptureError || !rv_closed || rv_pos <= 8) return false;
    uint32_t used = (uint32_t)rv_pos;
    memcpy(data, "ST01", 4);
    memcpy((unsigned char *)data + 4, &used, 4);
    return true;
}
bool rv_st_restore(const void *data, size_t length)
{
    if (!data || length != RV_ST_SIZE || rv_write || rv_read || rv_st_pending) return false;
    if (memcmp(data, "ST01", 4)) return false;
    uint32_t used;
    memcpy(&used, (const unsigned char *)data + 4, 4);
    if (used <= 8 || used > length) return false;
    rv_pos = 8;
    rv_end = used;
    rv_read = data;
    rv_closed = false;
    rv_st_pending = true;
    MemorySnapShot_Restore("rv.state", false);
    extern void m68k_go(int);
    m68k_go(true);
    rv_read = NULL;
    return !rv_st_pending && rv_closed && !bCaptureError && rv_pos == rv_end;
}

''')
    # Run the normal hardware and CPU restore path through its finalization.
    # Stop before executing instructions that can call frontend frame handlers.
    substitute('src/cpu/newcpu.c', b'\t\tm68k_run();\n\n\t\tif (quit_program < 0)', b'''
        extern bool rv_st_pending;
        if (rv_st_pending) {
            rv_st_pending = false;
            break;
        }
        m68k_run();

        if (quit_program < 0)''')
    start = raw.index(b'static const char *Serialize_ScratchPath(void)')
    end = raw.index(b'RETRO_API void retro_cheat_reset', start)
    substitute(port, raw[start:end], b'''
extern size_t rv_st_size(void);
extern bool rv_st_save(void *, size_t);
extern bool rv_st_restore(const void *, size_t);
RETRO_API size_t retro_serialize_size(void) { return rv_st_size(); }
RETRO_API bool retro_serialize(void *data, size_t size) { return rv_st_save(data, size); }
RETRO_API bool retro_unserialize(const void *data, size_t size) {
    if (!rv_st_restore(data, size)) return false;
    has_cpu_config_changed = false;
    return true;
}

''')


def philips_tape(directory, substitute):
    """Read-only P2000T cassettes, fixed 40-column mode and seekable snapshots."""
    p = 'src/libretro/m2000_libretro.c'

    def edit(old, new):
        substitute(p, old.encode(), new.encode())

    # 50 Hz x 960 frames. Clamp the last instruction when it crosses
    # the interrupt boundary. Do not left-shift negative PCM values.
    edit('#define SAMPLE_RATE 30000', '#define SAMPLE_RATE 48000')
    edit('void Sound(int toggle)', 'static int last = -1, sound_state, smooth;\nvoid Sound(int toggle)')
    edit('   static int last = -1;', '')
    edit('   static int sound_state = 0;', '')
    edit('   static int smooth = 0;', '')
    edit('sound_buf[pos]=val;', 'if (pos < 0) pos = 0;\n      sound_buf[pos < buf_size ? pos : buf_size-1] = val;')
    edit('sound_buf[i] << 10', 'sound_buf[i] * 4096')
    edit('(smooth << 1) + sound_state - smooth', 'smooth + sound_state')
    # The on-screen key selector renders all 40 columns. Keep indices
    # within the map throughout the wraparound, including the first key.
    edit('#define OSKS_TOTAL_CHARS 36', '#define OSKS_TOTAL_CHARS 40')
    edit('osks_mapping_t *osks_ptr  = osks_ascii_map + osks_index;\n'
         '      if (osks_index < OSKS_HIGHLIGHT_XPOS)\n'
         '         osks_ptr += osks_map_length;\n      osks_ptr -= OSKS_HIGHLIGHT_XPOS;',
         '''int start = (osks_index + osks_map_length - OSKS_HIGHLIGHT_XPOS) % osks_map_length;
      osks_mapping_t *osks_ptr = osks_ascii_map + start;''')
    edit('KeyMap[code / 8] &=', 'if ((unsigned)code < 80) KeyMap[code / 8] &=')
    edit('   /* check if we need to display OSKS', '''   if ((unsigned)x >= 40 || (unsigned)y >= 24 || (unsigned)si > 2
        || (unsigned)fg > 7 || (unsigned)bg > 7) return;
   /* check if we need to display OSKS''')
    edit('   int display_char = c +', '''   if ((unsigned)c >= NUMBER_OF_CHARS + saa5050_fnt_extra_size / (CHAR_WIDTH * CHAR_HEIGHT))
      c = 0;
   int display_char = c +''')
    # No default cassette, no writable path, never feed rewind a null stream.
    data = (directory / p).read_text()
    a = data.index('   /* if path to .cas')
    b = data.index('void retro_unload_game', a)
    edit(data[a:b], '''   if (!info || !info->path || strlen(info->path) >= FILENAME_MAX) return false;
   FILE *tape = fopen(info->path, "rb");
   if (!tape) return false;
   if (fseek(tape, 0, SEEK_END) || (rv_size = ftell(tape)) <= 0
       || rv_size > 32 * 1280 || rv_size % 1280 || fseek(tape, 0, SEEK_SET)) {
       fclose(tape); return false;
   }
   TapeBootEnabled = 1;
   InsertCassette(info->path, tape, true);
   return true;
}

''')
    edit('static char default_cas_path[MAX_PATH];',
         'static long rv_size;\nextern FILE *TapeStream;\nextern int BCount, doblank;')
    substitute('src/P2000.c', b'static int doblank=1;', b'int doblank=1, BCount;')
    substitute('src/P2000.c', b'static int BCount = 0;', b'')
    edit('size_t retro_serialize_size(void)', '''
struct rv_tape {
    int32_t offset, cycles, sound, smooth, last, flash, blank;
    uint8_t output, scroll, beep, cold, nmi;
};
size_t retro_serialize_size(void)''')
    edit('return sizeof(registers) +', 'return sizeof(struct rv_tape) + sizeof(registers) +')
    edit('   Z80_GetRegs(&registers);', '''   if (!TapeStream || !TapeProtect) return false;
   long offset = ftell(TapeStream);
   if (offset < 0 || offset > rv_size) return false;
   struct rv_tape t = {0};
   t.offset = offset; t.cycles = Z80_ICount;
   t.sound = sound_state; t.smooth = smooth; t.last = last;
   t.flash = BCount; t.blank = doblank;
   t.output = OutputReg; t.scroll = ScrollReg; t.beep = SoundReg;
   t.cold = ColdBoot; t.nmi = NMI;
   memcpy(data_, &t, sizeof t);
   data_ = (uint8_t *)data_ + sizeof t;
   Z80_GetRegs(&registers);''')
    edit('   const uint8_t *data = data_;', '''   struct rv_tape t;
   memcpy(&t, data_, sizeof t);
   if (!TapeStream || !TapeProtect || t.offset < 0 || t.offset > rv_size ||
       t.cycles < 1 || t.cycles > Z80_IPeriod || t.flash < 0 || t.flash >= 64 ||
       t.blank < 0 || t.blank > 1 || t.sound < -4096 || t.sound > 4096 ||
       t.smooth < -4096 || t.smooth > 4096 || t.last < -1 || t.last > 1 ||
       t.cold > 1 || t.nmi > 1 || fseek(TapeStream, t.offset, SEEK_SET)) return false;
   Z80_ICount = t.cycles;
   sound_state = t.sound; smooth = t.smooth; last = t.last;
   BCount = t.flash; doblank = t.blank;
   OutputReg = t.output; ScrollReg = t.scroll; SoundReg = t.beep;
   ColdBoot = t.cold; NMI = t.nmi;
   memset(display_char_buf, 0xff, 80 * 24 * sizeof(int));
   memset(sound_buf, 0, buf_size);
   const uint8_t *data = (const uint8_t *)data_ + sizeof t;''')


def prepare_sources(name, directory, commit):
    changes = {}
    if name == 'fmsx':
        changes['rv_cbios.c'] = fmsx_cbios(directory)

    def substitute(source, old, new):
        file = directory/source
        data = file.read_bytes()
        require(data.count(old) == 1, 'Upstream context differs ' + source)
        file.write_bytes(data.replace(old, new))
        changes[source] = digest(file)

    if name == 'lowresnx':
        header = Path(__file__).with_name('lowresnx_state.h')
        main = 'libretro/libretro_main.c'
        (directory/'libretro'/header.name).write_bytes(header.read_bytes())
        changes['libretro/'+header.name] = digest(header)

        def nx_section(start, end, new=b''):
            data = (directory/main).read_bytes()
            pos = data.index(start)
            substitute(main, data[pos:data.index(end, pos)], new)

        nx_section(b'RETRO_API size_t retro_serialize_size(void)', b'RETRO_API void retro_cheat_reset',
                   b'#include "lowresnx_state.h"\n\n')
        nx_section(b'    struct retro_keyboard_callback kcb', b'\n}')
        # Explicit one-pad profile with no hidden BIOS intro. Compile at
        # load so a failed program cannot produce READY.
        substitute(main, b'    bootNX();', b'    mainState = MainStateUndefined;')
        nx_section(b'            if (mainState == MainStateBootIntro)', b'            return true;',
                   b'''            runMainProgram();
            if (mainState != MainStateRunningProgram) return false;
            const struct Tokenizer *t = &core->interpreter->tokenizer;
            bool pad = false;
            for (int k = 0; k < t->numTokens; k++) {
                switch (t->tokens[k].type) {
                case TokenTOUCHSCREEN: case TokenKEYBOARD: case TokenINPUT:
                case TokenFILES: case TokenLOAD: case TokenSAVE: return false;
                case TokenGAMEPAD: pad = true; break;
                default: break;
                }
            }
            if (!pad) return false;
''')
        nx_section(b'        for (int i = 0; i < NUM_GAMEPADS;', b'        if (hasPressesPause',
                   b'        hasInput = update_gamepad(0);\n')
        nx_section(b'        if (update_mouse())', b'        switch (mainState)')
        nx_section(b'                if (hasInput', b'                break;\n        }')
    if name == 'lutro':
        import runpy
        adapter = Path(__file__).with_name('lutro_port.py')
        runpy.run_path(str(adapter))['prepare'](directory, substitute)
        changes[adapter.name] = digest(adapter)
    if name == 'vemulator':
        import runpy
        shared = Path(__file__).with_name('emux_port.py')
        adapter = Path(__file__).with_name('vmu_port.py')
        scalar = runpy.run_path(str(shared))['_SCALAR']
        header = runpy.run_path(str(adapter))['prepare'](directory, substitute, scalar)
        changes['rv_state.h'] = digest(header)
        changes[shared.name] = digest(shared)
        changes[adapter.name] = digest(adapter)
    if name in ('fixgb', 'fixnes'):
        import runpy
        shared = Path(__file__).with_name('emux_port.py')
        adapter = Path(__file__).with_name('fix_ports.py')
        scalar = runpy.run_path(str(shared))['_SCALAR']
        header = runpy.run_path(str(adapter))['prepare'](directory, substitute, name, scalar)
        changes['rv_state.h'] = digest(header)
        changes[shared.name] = digest(shared)
        changes[adapter.name] = digest(adapter)
    if name == 'm2000':
        philips_tape(directory, substitute)
    if name in ('emux_sms', 'emux_chip8', 'emux_nes', 'emux_gb'):
        import runpy
        adapter = Path(__file__).with_name('emux_port.py')
        header = runpy.run_path(str(adapter))['prepare'](directory, substitute, name[5:])
        changes['include/rv_state.h'] = digest(header)
        changes['emux_port.py'] = digest(adapter)
    if name == 'puzzlescript':
        # The engine consumes JSON terminated by NUL. Refuse malformed
        # buffers before constructing the string. No anonymous demo mode.
        port = 'src/core.cpp'
        substitute(port, b'if (size <= SERIALIZE_MAX_SIZE) {',
                   b'if (data && size == SERIALIZE_MAX_SIZE && static_cast<const char*>(data)[size-1] == 0) {')
        substitute(port, b'if (info && info->data) {',
                   b'if (!(info && info->path && info->data && info->size)) return false;\n    {')
        substitute(port, b'bool no_rom = true;', b'bool no_rom = false;')
        # The single-thread port turns native_sleep into a no-op. Its
        # 100 Hz audio clock must not advance the 17 ms simulation on
        # every 10 ms presentation tick. Keep its own clock and phase.
        substitute('src/gameloop.cpp', b'js_context->eval(std::string("main();"), "main");',
                   b'js_context->eval(std::string("if (simulator_time < 0 || simulator_time + '
                   b'deltatime <= native_time_elapsed()) main();"), "main");')
    if name == 'mupen64plus_next':
        # Build only Angrylion with the cxd4 RSP. GL/Vulkan requests are
        # refused, so the worker needs neither GPU access nor a GL loader.
        substitute('Makefile', b'include Makefile.common', b'''include Makefile.common
SOURCES_CXX := $(filter-out $(VIDEODIR_GLIDEN64)/% $(ROOT_DIR)/custom/GLideN64/%,$(SOURCES_CXX))
SOURCES_C := $(filter-out $(LIBRETRO_COMM_DIR)/glsm/%,$(SOURCES_C))''')
        substitute('mupen64plus-rsp-cxd4/su.c', b'extern pu8 DMEM;\nextern pu8 IMEM;',
                   b'pu8 DMEM;\npu8 IMEM;')
        plugin = 'mupen64plus-core/src/plugin/plugin.c'
        substitute(plugin, b'DEFINE_GFX(gln64);', b'')
        substitute(plugin, b'          gfx = gfx_gln64;', b'          return;')
        substitute('mupen64plus-core/src/main/main.c', b'    Config_LoadConfig();',
                   b'    /* The GL renderer is excluded from this build. */')
        port = 'libretro/libretro.c'
        raw = (directory/port).read_bytes()
        def between(begin, end, offset=0):
            i = raw.index(begin, offset)
            return raw[i:raw.index(end, i)]
        substitute(port, between(b'void context_reset(void)\n{', b'static bool context_framebuffer_lock('),
                   b'void context_reset(void) { reinit_gfx_plugin(); }\n')
        substitute(port, between(b'    glsm_ctx_params_t params = {0};', b'    game_data = malloc(game->size);'),
                   b'''    format_saved_memory();
    update_variables(true);
    if (current_rdp_type != RDP_PLUGIN_ANGRYLION || current_rsp_type != RSP_PLUGIN_CXD4) return false;
    init_audio_libretro(audio_buffer_size);
''')
        substitute(port, between(b'void retro_unload_game(void)\n{', b'    cleanup_global_paths();'),
                   b'void retro_unload_game(void)\n{\n')
        substitute(port, between(b'    if(current_rdp_type == RDP_PLUGIN_GLIDEN64)',
                                  b'    if (libretro_swap_buffer)', raw.index(b'void retro_run (void)')),
                   b'    co_switch(game_thread);\n')
        # Remove just the two GL-only blocks around each state transfer.
        states = raw[raw.index(b'bool retro_serialize(void *data, size_t size)'):]
        non_gl, count = re.subn(rb'   if \(current_rdp_type == RDP_PLUGIN_GLIDEN64\)\s*\n   \{.*?\n   \}\n',
                                b'', states, flags=re.S)
        require(count == 4 and non_gl.count(b'while (!retro_savestate_complete)') == 2,
                'Unexpected state dispatch')
        # Yield at the completed VI interrupt, where the regular core can
        # take a save job. No advancing the console (or audio/video callbacks)
        # outside retro_run, and no asynchronous writes to a returned buffer.
        base = 'mupen64plus-core/src/'
        substitute(base+'main/main.c', b'    retro_return();', b'')
        vi = b'            call_interrupt_handler(&r4300->cp0, 0);'
        substitute(base+'device/r4300/interrupt.c', vi,
                   vi + b'\n            { extern void retro_return(void); retro_return(); }')
        save = base+'main/savestates.c'
        substitute(save, b'char queue[1024];\n\n    struct savestate_work',
                   b'char queue[1024] = {0};\n\n    struct savestate_work')
        substitute(save, b'save = malloc(sizeof(*save));', b'save = calloc(1, sizeof(*save));')
        substitute(save, b'save->data = curr = malloc(save->size);',
                   b'save->data = curr = calloc(1, save->size);')
        substitute(save, b'queue_work(&save->work);', b'savestates_save_m64p_work(&save->work);')
        substitute(port, states, b'''bool retro_serialize(void *data, size_t size)
{
    if (initializing || g_dev.r4300.cp0.interrupt_unsafe_state || !data ||
        size != retro_serialize_size()) return false;
    savestates_set_job(savestates_job_save, savestates_type_m64p, data);
    return savestates_save() == 1;
}

bool retro_unserialize(const void *data, size_t size)
{
    if (initializing || g_dev.r4300.cp0.interrupt_unsafe_state || !data ||
        size != retro_serialize_size()) return false;
    savestates_set_job(savestates_job_load, savestates_type_m64p, data);
    return savestates_load() == 1;
}

''' + non_gl[non_gl.index(b'//Needed to be able to detach controllers'):])
        audio = 'custom/mupen64plus-core/plugin/audio_libretro/audio_backend_libretro.c'
        for frames in (b'output_frames', b'data.output_frames'):
            send = b'audio_batch_cb(out, ' + frames + b');'
            substitute(audio, send, send + b' if (ret == 0 || ret > ' + frames + b') return;')
        substitute(port, b'retro_log_printf_t log_cb = NULL;', b'''#include <stdarg.h>
static void fallback_log(enum retro_log_level level, const char *fmt, ...) {
    if (level < RETRO_LOG_WARN) return;
    va_list list;
    va_start(list, fmt);
    vfprintf(stderr, fmt, list);
    va_end(list);
}
retro_log_printf_t log_cb = fallback_log;''')
        substitute(port, b'        log_cb = NULL;', b'        log_cb = fallback_log;')
        substitute('custom/mupen64plus-next_common.h', b'#define FLAVOUR_VERSION "-OpenGL"',
                   b'#define FLAVOUR_VERSION "-Software"')
    if name == 'desmume':
        root = 'desmume/src/'
        lr = root + 'frontend/libretro/'
        port, cart, wifi = lr+'libretro.cpp', root+'mc.cpp', root+'wifi.cpp'
        substitute(lr+'Makefile.libretro', b'-DHAVE_OPENGL -std=gnu++11', b'-std=gnu++11')
        # The log interface is optional, as it is in the saved-file path.
        line = b'    log_cb(RETRO_LOG_INFO, "Setting %s color depth.'
        substitute(port, line, b'    if (log_cb) ' + line.lstrip())
        substitute(wifi, b'#include <pcap/pcap.h>', b'#define NO_PCAP\ntypedef void* pcap_pkthdr;')
        raw = (directory/wifi).read_bytes()
        start = raw.index(b'bool AdhocCommInterface::Start(')
        stop = raw.index(b'SoftAPCommInterface::SoftAPCommInterface()', start)
        substitute(wifi, raw[start:stop], b'''bool AdhocCommInterface::Start(WifiHandler *) { return false; }
void AdhocCommInterface::Stop() {}
size_t AdhocCommInterface::TXPacketSend(u8 *, size_t) { return 0; }
int AdhocCommInterface::_RXPacketGetFromSocket(RXRawPacketData &) { return 0; }
void AdhocCommInterface::RXPacketGet() {}

''')
    if name == 'desmume2015':
        root = 'desmume/src/'
        cart, port = root + 'mc.cpp', root + 'libretro/libretro.cpp'
        original = (directory / port).read_bytes()
        substitute(port, original, legacy_screen_gap(original))
        # The older port accesses FILE through get_fp(), even from its
        # state reader. Use the same bounded in-memory device throughout.
        substitute(root + 'mc.h', b'EMUFILE_FILE *fpMC;', b'EMUFILE *fpMC;')
        raw = (directory/cart).read_bytes()
        old = b'fread(&data[0], 1, fsize, fpMC->get_fp())'
        require(raw.count(old) == 3, 'Unexpected legacy DS save read')
        substitute(cart, raw, raw.replace(old, b'fpMC->fread(data.data(), fsize)'))
        substitute(cart, b'fwrite((char*)&data[0], 1, fsize, fpMC->get_fp());',
                   b'fpMC->fwrite(data.data(), fsize);')
        substitute(cart, b'return fwrite(&val, 1, 1, fpMC->get_fp())?true:false;',
                   b'fpMC->fwrite(&val, 1); return true;')
        substitute(cart, b'fsize = size;\n\tfwrite(data, 1, size, fpMC->get_fp());\n\tensure(size, fpMC);',
                   b'if (!fpMC || size != fsize) return false;\n\tfpMC->fwrite(data, size);')
        substitute(cart, b'EMUFILE_FILE *fp = fpOut?fpOut:fpMC;',
                   b'if (!fpOut) return;\n\tEMUFILE_FILE *fp = fpOut;')
    if name in ('desmume', 'desmume2015'):
        # Regular DS only. Give libretro a cartridge-sized memory buffer
        # before frame zero. DSV files, their headers and conversion
        # routines never participate in the worker save channel.
        substitute(root+'mc.h', b'\tBackupDevice();', b'''\tBackupDevice();
    u32 directSize() const { return fsize; }
    void *directData();''')
        token = b'BackupDevice::BackupDevice()'
        substitute(cart, token, b'''#include "rv-geometry/src/ROMList.h"
void *BackupDevice::directData() {
    return fpMC && fsize && fpMC->size() == fsize
        ? static_cast<EMUFILE_MEMORY*>(fpMC)->buf() : nullptr;
}
''' + token)
        raw = (directory/cart).read_bytes()
        path_buffer = b'PATH_MAX_LENGTH' if name == 'desmume2015' else b'MAX_PATH'
        start = raw.index(b'\tchar buf[' + path_buffer + b']', raw.index(token))
        end = raw.index(b'\treset();\n}', start)
        substitute(cart, raw[start:end], b'''    u32 code;
    memcpy(&code, gameInfo.header.gameCode, sizeof code);
    u32 geometry = 2; // default to 8 KiB EEPROM on unlisted carts
    for (const auto &rec : ROMList) {
        if (rec.GameCode == code) { geometry = rec.SaveMemType; break; }
    }
    static const u32 sizes[] = {0, 512, 8192, 65536, 131072, 262144, 524288, 1048576};
    static const u32 widths[] = {0, 1, 2, 2, 2, 3, 3, 3};
    if (geometry == 0 || geometry >= 8) return;
    addr_size = widths[geometry];
    fsize = sizes[geometry];
    fpMC = new EMUFILE_MEMORY(fsize);
    std::vector<u8> initial(fsize, uninitializedValue);
    fpMC->fwrite(initial.data(), fsize);
    fpMC->fseek(0, SEEK_SET);
    state = RUNNING;
''')
        substitute(cart, b'\tfsize = data.size();\n#ifndef _DONT_SAVE_BACKUP',
                   b'    if (!fpMC || data.size() != fsize) return false;\n#ifndef _DONT_SAVE_BACKUP')
        substitute(cart, b'\tensure(data.size(), fpMC);', b'    // Keep the exact raw size.')
        substitute(cart, b'ensure(addr+1);', b'''addr %= fsize;
                    fpMC->fseek(addr, SEEK_SET);''')
        # Chip select is released after *every* unheld transfer, including
        # a single-byte write-enable directly following an unheld read.
        # The upstream falling-edge check alone merges these commands.
        command = b'u8 BackupDevice::data_command(u8 val, u8 PROCNUM)\n{'
        substitute(cart, command, command + b'''
    if (!fpMC || !fsize) return 0xff;
    if ((MMU.AUX_SPI_CNT & 0x2040) == 0x2000) reset_command();''')
        substitute(cart, b'if (addr_counter == addr_size)\n\t\t\t\t\t\tfpMC->fseek(addr, SEEK_SET);',
                   b'if (addr_counter == addr_size) fpMC->fseek(addr % fsize, SEEK_SET);')
        if name == 'desmume2015':
            substitute(port, b'if (execute == -1)', b'if (execute == -1 || !MMU_new.backupDevice.directData())')
        else:
            substitute(port, b'if (NDS_LoadROM(game->path) < 0)',
                       b'if (NDS_LoadROM(game->path) < 0 || !MMU_new.backupDevice.directData())')
        for prefix, call in ((b'void *retro_get_memory_data', b'directData()'),
                             (b'size_t retro_get_memory_size', b'directSize()')):
            func = prefix + b'(unsigned type)\n{'
            substitute(port, func, func + b'\n   if (type == RETRO_MEMORY_SAVE_RAM) return MMU_new.backupDevice.'
                       + call + b';')
        substitute(port, b'return 1024 * 1024 * 12;', b'return 1024 * 1024 * 16;')

    if name == 'uw8':
        cart = 'uw8.c'
        # Only the uncompressed, fixed-memory form is admitted. Both
        # interpreters refer to the module bytes until deinitialization.
        substitute(cart, b'retro_audio_sample_t audio_cb;', b'''retro_audio_sample_t audio_cb;
static retro_audio_sample_batch_t batch;
static void *program;
static int16_t channel(float sample) {
    if (!isfinite(sample)) return 0;
    return (int16_t)(fminf(1.0f, fmaxf(-1.0f, sample)) * 32767.0f);
}''')
        for part in (b'GameState', b'AudioState'):
            substitute(cart, b'malloc(sizeof(' + part + b'))', b'calloc(1, sizeof(' + part + b'))')
        token = b'gameState->pixels32 = malloc(320*240*4);'
        substitute(cart, token, b'''if (!game || !game->data || game->size < 8 || game->size > (1 << 18)
        || memcmp(game->data, "\\0asm\\1\\0\\0\\0", 8) || !gameState || !audioState || !batch)
        return false;
    ''' + token)
        substitute(cart, b'm3_FreeRuntime(loaderRuntime);', b'''m3_FreeRuntime(loaderRuntime);
    program = cartWasm;
    if (!cartWasm || cartSize != game->size || !gameState->pixels32) return false;''')
        token = b'audioState->sampleIndex = 0;'
        substitute(cart, token + b'\n\n\tgameState->initialMemory', token + b'''
    if (!gameState->hasUpdFunc || m3_GetArgCount(gameState->updFunc)
        || m3_GetRetCount(gameState->updFunc)
        || gameState->runtime.cart->numGlobals > 1024
        || audioState->runtime.cart->numGlobals != gameState->runtime.cart->numGlobals
        || m3_GetMemorySize(gameState->runtime.runtime) != (1u << 18)
        || m3_GetMemorySize(audioState->runtime.runtime) != (1u << 18)) return false;
    if (audioState->hasSnd && (m3_GetArgCount(audioState->snd) != 1
        || m3_GetArgType(audioState->snd, 0) != c_m3Type_i32
        || m3_GetRetCount(audioState->snd) != 1
        || m3_GetRetType(audioState->snd, 0) != c_m3Type_f32)) return false;
    gameState->initialMemory''')
        substitute(cart, b'retro_bind[]', b'retro_bind[RETRO_DEVICE_ID_JOYPAD_R3+1]')
        substitute(cart, b'void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) {}',
                   b'void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { batch = cb; }')
        token = b'for(int i = 0; i < 44100/60; ++i)'
        substitute(cart, token, b'int16_t pcm[2*735];\n    ' + token)
        for side in (b'left', b'right'):
            token = (b'm3_CallV(audioState->snd, audioState->sampleIndex++);\n'
                     b'\t\t\tm3_GetResultsV(audioState->snd, &' + side + b');')
            substitute(cart, token, b'''verifyM3(audioState->runtime.runtime, m3_CallV(audioState->snd, audioState->sampleIndex++));
            verifyM3(audioState->runtime.runtime, m3_GetResultsV(audioState->snd, &''' + side + b'));')
        substitute(cart, b'audio_cb((int16_t)(left * 32767.0f), (int16_t)(right * 32767.0f));\n\t}',
                   b'''pcm[2*i] = channel(left);
        pcm[2*i+1] = channel(right);
    }
    batch(pcm, 735);''')
        # A state includes both memories, both clocks and scalar registers.
        # Never put C addresses or Wasm function references into save files.
        data = (directory/cart).read_bytes()
        start = data.index(b'size_t\nretro_serialize_size(void)')
        stop = data.index(b'void\nretro_deinit(void)')
        substitute(cart, data[start:stop], b'''#define BANK (1u << 18)
static size_t bank_size(void) {
    return BANK + 32 + 8 * gameState->runtime.cart->numGlobals;
}
static void transfer_bank(Uw8Runtime *r, uint8_t *data, bool loading) {
    if (loading) memcpy(r->memory_c.data, data, BANK);
    else memcpy(data, r->memory_c.data, BANK);
    data += BANK;
    /* The seven scalar platform registers follow the two import pointers. */
    _Static_assert(offsetof(Z_platform_instance_t, w2c_g6) + 4 -
                   offsetof(Z_platform_instance_t, w2c_g0) == 32, "Platform register size");
    uint8_t *base = (uint8_t *)&r->platform_c + offsetof(Z_platform_instance_t, w2c_g0);
    if (loading) memcpy(base, data, 32);
    else memcpy(data, base, 32);
    data += 32;
    for (uint32_t i=0; i<r->cart->numGlobals; i++, data+=8) {
        IM3Global g = r->cart->globals + i;
        if (loading) {
            if (g->isMutable) memcpy(&g->i64Value, data, 8);
        } else memcpy(data, &g->i64Value, 8);
    }
}
size_t retro_serialize_size(void) {
    return 2 * bank_size() + 8;
}
bool retro_serialize(void *out, size_t size) {
    if (!out || size != retro_serialize_size()) return false;
    uint8_t *data = out;
    memcpy(data, &gameState->frameNumber, 4);
    memcpy(data+4, &audioState->sampleIndex, 4);
    transfer_bank(&gameState->runtime, data+8, false);
    transfer_bank(&audioState->runtime, data+8+bank_size(), false);
    return true;
}
bool retro_unserialize(const void *in, size_t size) {
    if (!in || size != retro_serialize_size()) return false;
    uint8_t *data = (uint8_t *)in;
    memcpy(&gameState->frameNumber, data, 4);
    memcpy(&audioState->sampleIndex, data+4, 4);
    transfer_bank(&gameState->runtime, data+8, true);
    transfer_bank(&audioState->runtime, data+8+bank_size(), true);
    memcpy(audioState->registers, gameState->memory+0x50, 32);
    return true;
}

''')
        substitute(cart, b'm3_FreeEnvironment(gameState->env);', b'''m3_FreeEnvironment(gameState->env);
    free(program);
    program = NULL;
    wasm_rt_free();''')
    if name in ('nside_sfc_balanced', 'higan_sfc'):
        higan = name == 'higan_sfc'
        port = 'higan' if higan else 'nSide'
        if higan:
            substitute('higan/GNUmakefile', b'flags += -I. -I..',
                       b'cppflags += -include stdexcept\nflags += -I. -I..')
        base = port + '/target-libretro/'
        cpp = base + 'libretro.cpp'
        header = cpp if higan else base + 'libretro.hpp'
        # nall uses getpwuid in static initialisers. The managed worker
        # intentionally has no passwd database or host home directory.
        substitute('nall/path.hpp', b'  struct passwd* userinfo = getpwuid(getuid());\n'
                   b'  string result = userinfo->pw_dir;', b'  string result = ".";')
        substitute(port + '/GNUmakefile', b'  flags += -fopenmp\n  link += -fopenmp',
                   b'  flags += -fstack-protector-strong\n'
                   b'  link += -Wl,-z,relro,-z,now,-z,noexecstack')
        # The original ports unconditionally call a nullable logger and
        # deliver single samples. Keep a bounded batch for one frame.
        substitute(header, b'static retro_log_printf_t libretro_print;', b'''
#include <stdarg.h>
#include <stdio.h>
static void diagnostic(enum retro_log_level level, const char *fmt, ...) {
  if (level < RETRO_LOG_WARN) return;
  va_list args;
  va_start(args, fmt);
  vdprintf(2, fmt, args);
  va_end(args);
}
static retro_log_printf_t libretro_print = diagnostic;
static retro_audio_sample_batch_t submit;
static int16_t samples_lr[2048];
static size_t pairs;
static void flush_pairs() {
  if (pairs && submit(samples_lr, pairs) != pairs) abort();
  pairs = 0;
}''')
        substitute(cpp, b'retro_set_audio_sample_batch(retro_audio_sample_batch_t)' +
                   (b'\n' if higan else b' ') + b'{\n}',
                   b'retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { submit = cb; }')
        substitute(cpp if higan else base + 'program.cpp', b'audio_cb(left, right);',
                   b'''if (!submit) { audio_cb(left, right); return; }
  if (pairs == 1024) flush_pairs();
  samples_lr[pairs * 2] = left;
  samples_lr[pairs * 2 + 1] = right;
  ++pairs;''')
        substitute(cpp, b'program->emulator->run();', b'program->emulator->run(); flush_pairs();')
        if higan:
            # Only standard, single-program LoROM cartridges are admitted
            # here. Keep save.ram and srm out of higan's folder handler.
            substitute(base + 'libretro-sfc.cpp', b'#include <sfc/interface/interface.hpp>',
                       b'#include <sfc/sfc.hpp>\n#undef platform')
            substitute(cpp, b'if (!loaded_manifest(id) && id != BackendSpecific::system_id && name == "save.ram")\n\t\tname = "srm";',
                       b'if (name == "save.ram" || name == "srm") return {};')
            substitute(cpp, b'''RETRO_API void *retro_get_memory_data(unsigned id)
{
	return nullptr;
}

RETRO_API size_t retro_get_memory_size(unsigned id)
{
	return 0;
}''', b'''RETRO_API void *retro_get_memory_data(unsigned id)
{
  if (id != RETRO_MEMORY_SAVE_RAM || !SuperFamicom::cartridge.ram.size()) return nullptr;
  return SuperFamicom::cartridge.ram.data();
}

RETRO_API size_t retro_get_memory_size(unsigned id)
{
  return id == RETRO_MEMORY_SAVE_RAM ? SuperFamicom::cartridge.ram.size() : 0;
}''')
        else:
            # Without a battery the reference switch falls through to
            # RETRO_MEMORY_SYSTEM_RAM, exposing ordinary work RAM as SRAM.
            for expression, empty in ((b'SuperFamicom::necdsp.dataRAM', b'nullptr'),
                                      (b'2048 * sizeof(uint16)', b'0')):
                old = b'return ' + expression + b';\n    }\n  }'
                substitute(base + 'libretro-sfc.cpp', old, old[:-3] + b'    return ' + empty + b';\n  }')
    if name == 'mesen2':
        port = 'Libretro/libretro.cpp'
        substitute(port, b'env_cb(RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2, &core_opt_info);', MESEN_V0)
        # Match the emulator's repeatable cartridge test mode for new
        # saves. Existing save data loads after this initialization. Keep
        # mapper-specific initialization and the erased GBA flash value.
        opening = b'result = _emu->LoadRom(romData, VirtualFile(), false, false);'
        substitute(port, opening, b'''
            _emu->GetSettings()->GetSmsConfig().RamPowerOnState = RamState::AllZeros;
            _emu->GetSettings()->GetSnesConfig().RamPowerOnState = RamState::AllZeros;
            _emu->GetSettings()->GetGameboyConfig().RamPowerOnState = RamState::AllZeros;
            ''' + opening)
        # No HD texture packs in the read-only cartridge sandbox. Preserve
        # actual video frame dimensions and reject any oversized frame.
        substitute(port, b'MaxOutputWidth = 1365;', b'MaxOutputWidth = 1024;')
        substitute(port, b'_saveStateSize = ((ss.str().size() + 0x400) & ~0x3FF);',
                   b'_saveStateSize = ((ss.str().size() * 2 + 0x10000) & ~0x3FF);')
        substitute('Makefile.libretro', b'MESENFLAGS += -O3', b'MESENFLAGS += -O2')
        for collection in ('CORE', 'UTIL', 'SEVENZIP', 'LUA'):
            prefix = (collection + 'OBJ :=').encode()
            suffix = (collection + 'SRC := $(sort $(' + collection + 'SRC))\n').encode()
            substitute('Makefile.libretro', prefix, suffix + prefix)
    if name == 'gearlynx':
        # The developer cartridge path already sets the PC directly from
        # BS93 and copies code to RAM. Keep the real cartridge BIOS gate
        # intact and reject all non-BS93 media at both ends.
        port = 'platforms/libretro/libretro.cpp'
        substitute(port, b'        load_bootroms(core);', b'')
        substitute(port, b'if (!load_rom(core, &info[content], game_path))',
                   b'if (!load_rom(core, &info[content], game_path) || '
                   b'core->GetMedia()->GetType() != Media::MEDIA_HOMEBREW)')
        src = 'src/gearlynx_core.cpp'
        gate = b'!m_media->IsBiosLoaded() && m_media->GetType() != Media::MEDIA_HOMEBREW'
        substitute(src, b'if (!m_media->IsBiosLoaded())', b'if (' + gate + b')')
        substitute(src, b'bool status_screen = !m_media->IsBiosLoaded() ||',
                   b'bool status_screen = (' + gate + b') ||')
        # No standard cartridge probes on a BS93 image. The normal probe
        # prints a spurious error with raw bytes from the program header.
        media = 'src/media.cpp'
        raw = (directory / media).read_bytes()
        start = raw.index(b'    if ((m_rom_size > 0x40) && GatherLynx2Header(buffer))')
        end = raw.index(b'    if (m_rom_size > GLYNX_MAX_ROM_SIZE)', start)
        substitute(media, raw[start:end], b'''    if (size <= 10 || size > 0xfc00 || !GatherBS93Header(buffer) ||
            m_homebrew_size != size - 10 || m_homebrew_boot_address < 10 ||
            m_homebrew_boot_address + m_homebrew_size > 0xfc00)
        return false;
    m_rom_size = m_homebrew_size;
    buffer += 10;
    m_type = MEDIA_HOMEBREW;

''')
    if name == 'hatari':
        hatari_floppy(directory, substitute)
    if name == 'hatari2014':
        # Same open firmware used by HatariB. Do not discover or mount
        # any TOS image from the host. Keep the normal TOS loader checks.
        port = 'libretro/libretro.c'
        raw = (directory / port).read_bytes()
        start = raw.index(b'// Verify if tos.img is present')
        end = raw.index(b'const char *full_path;', start)
        substitute(port, raw[start:end], b'/* Built-in EmuTOS */\n    ')
        # Send interleaved samples from the native buffer in order. The
        # upstream scalar call advances the same pointer twice, unsequenced.
        pcm = raw[raw.index(b'for(x = 0; x < snd_sampler; x++)'):
                  raw.index(b'audio_cb(*p++,*p++);') + len(b'audio_cb(*p++,*p++);')]
        substitute(port, pcm, b'audio_batch_cb(p, snd_sampler);')
        # The cartridge profile supplies only drive A. Without an ACSI
        # image the port passes an empty filename and its CLI rejects it.
        cli = 'libretro/cmdline.c'
        args = (directory / cli).read_bytes()
        start = args.index(b'if (RETRO_GD[0] == 0 && RETRO_IDE[0]==0)')
        end = args.index(b'else', args.index(b'Add_Option("--ide-master");', start))
        substitute(cli, args[start:end], b'/* Single ST floppy */\n   }\n   ')
        # Only TT/Falcon hardware maps the persistent NVRAM registers.
        for call in (b'NvRam_Init();', b'NvRam_UnInit();'):
            substitute('src/main.c', call,
                       b'if (ConfigureParams.System.nMachineType == MACHINE_TT || '
                       b'ConfigureParams.System.nMachineType == MACHINE_FALCON) ' + call)
        substitute(port, b'vfprintf(stderr, fmt, va);',
                   b'if (level >= RETRO_LOG_WARN) vfprintf(stderr, fmt, va);')
        substitute('src/tos.c', b'int TOS_LoadImage(void)',
                   b'#include <stdint.h>\n#include "../system/emutos/etos192uk.h"\nint TOS_LoadImage(void)')
        substitute('src/tos.c',
                   b'pTosFile = HFile_Read(ConfigureParams.Rom.szTosImageFileName, &nFileSize, pszTosNameExts);',
                   b'nFileSize = etos192uk_len;\n\tpTosFile = malloc(nFileSize);\n'
                   b'\tif (pTosFile) memcpy(pTosFile, etos192uk, nFileSize);')
    if name == 'puae2021':
        # This port starts with old_frame=true. Send its initialized
        # bitmap before requesting a repeat in this one-game worker.
        substitute('libretro/libretro-core.c', b'video_cb((old_frame) ? NULL : retro_bmp',
                   b'static bool sent_frame = false;\n'
                   b'   bool duplicate = old_frame && sent_frame;\n'
                   b'   sent_frame = true;\n'
                   b'   video_cb(duplicate ? NULL : retro_bmp')
    if name in ('puae', 'puae2021'):
        # Two unconditional per-file debug traces swamp the bounded worker
        # stream when an emulated floppy drive checks for its sidecars.
        # Keep actual failures and the log callback below.
        vfs = 'libretro-common/vfs/vfs_implementation.c'
        substitute(vfs, b'printf("%s \'%s\' %d  \\n", __func__, path, mode);\n', b'')
        substitute(vfs, b'printf("%s\\n", __func__);\n', b'')
    if name == 'dosbox':
        # DOSBox-X. Use only the CPU interpreter. Keep the worker's
        # bounds for software VGA even if DOS changes modes at runtime.
        dosbox_single_program(directory, substitute)
        substitute('libretro/config.h', b'#define C_DYNREC 1', b'#undef C_DYNREC')
        port = 'libretro/libretro.cpp'
        substitute(port, b'info->geometry.max_width = 1920;', b'info->geometry.max_width = 1024;')
        substitute(port, b'info->geometry.max_height = 1200;', b'info->geometry.max_height = 1024;')
        substitute(port, b'{ frame_w, frame_h, 1920, 1200,', b'{ frame_w, frame_h, 1024, 1024,')
        substitute(port, b'frame.resize((size_t)w * h);',
                   b'if (w > 1024 || h > 1024) {\n'
                   b'        environ_cb(RETRO_ENVIRONMENT_SHUTDOWN, nullptr);\n'
                   b'        return;\n    }\n    frame.resize((size_t)w * h);')
    if name == 'dosbox_pure':
        # Preserve DOSBox's fixed save-state device table. No frontend
        # network callbacks, external drives, or accelerated renderer.
        substitute('dosbox_pure_libretro.cpp', b'DBP_Network_SetCallbacks(environ_cb);', b'')
        substitute('core_options.h', b'// dynamically filled in retro_init',
                   b'{ "disabled", "Disabled" }')
        main = 'dosbox_pure_libretro.cpp'
        raw = (directory / main).read_bytes()
        start = raw.index(b'static void set_variables(bool force_midi_scan = false)')
        end = raw.index(b'const char* DBP_Option::Get(', start)
        substitute(main, raw[start:end], DOS_V0 +
                   b'static void set_variables(bool = false) { rv_options(environ_cb); }\n\n')
    if name == 'hatarib':
        # Guest floppy images never need host SCSI device notifications.
        # Resolve all math symbols at link time, including assembler tables.
        substitute('makefile', b'$(OBJECTS) $(HATARILIBS) $(HATARILIBS2)\n',
                   b'$(OBJECTS) $(HATARILIBS) $(HATARILIBS2) -lm -Wl,-z,defs\n')
        # The managed ST preset allows the standard RGB monitor only.
        # Cap the negotiated viewport, never truncate a larger stride
        # or silently rescale a frame. The worker enforces actual sizes.
        substitute('core/core.c', b'info->geometry.max_width = VIDEO_MAX_W;',
                   b'info->geometry.max_width = 1024;')
        substitute('core/core.c', b'core_video_buffer = data;',
                   b'core_video_buffer = data ? data : blank_screen;')
        config = 'core/core_config.c'
        begin = b'void core_config_set_environment(retro_environment_t cb)'
        raw = (directory/config).read_bytes()
        start = raw.index(b'struct retro_variable* dv0 = CORE_OPTIONS_V0;')
        stop = raw.index(b'\n\t}', start)
        substitute(config, raw[start:stop], b'rv_options(cb);')
        substitute(config, begin, b'#include <stdio.h>\n#include <string.h>\n' + HATARI_V0 + begin)
    if name in ('puae', 'puae2021') or name.startswith('vice_'):
        adapter = 'libretro/libretro-core.c'
        source = (directory/adapter).read_bytes()
        substitute(adapter, source, vice_hotkeys(source))
        # The VFS build uses RFILE and defines stderr as 0. Pass the real
        # diagnostic descriptor to libc rather than a NULL FILE pointer.
        substitute(adapter, b'vfprintf(stderr, fmt, va);',
                   b'if (level >= RETRO_LOG_WARN) vdprintf(2, fmt, va);')
    if name in ('vice_xpet', 'vice_xcbm2'):
        # The CRTC snapshot contains total scanlines for timing, including
        # blanking. The normal resize path uses displayed lines instead.
        # For example, the 4032 frame spans 400 lines, with only 25*8 visible.
        # Match crtc_raster_draw_alarm_handler and preserve the frame clock.
        substitute('vice/src/crtc/crtc-snapshot.c', b'    crtc_update_window();',
                   b'''    if (!ef) {
        const int total = crtc.framelines;
        crtc.framelines = crtc.regs[CRTC_REG_VDISP] * (crtc.regs[CRTC_REG_SCANLINE] + 1);
        crtc_update_window();
        crtc.framelines = total;
    }''')
        # A custom CRTC mode must fit the announced raster before the
        # native renderer writes anything into the frontend bitmap.
        substitute('retrodep/video.c', b'   /* Save rectangle size */', b'''   if (w > WINDOW_WIDTH || h > WINDOW_HEIGHT) {
      extern void rv_geometry_failure(void);
      rv_geometry_failure();
      return;
   }
   /* Save rectangle size */''')
        substitute(adapter, b'static retro_environment_t environ_cb = NULL;',
                   b'static retro_environment_t environ_cb = NULL;\r\n'
                   b'void rv_geometry_failure(void) { environ_cb(RETRO_ENVIRONMENT_SHUTDOWN, NULL); }')
    if name == 'vice_x64dtv':
        # x64dtv advertises the three embedded ROMs but leaves their
        # data pointers null. Its C64 fallback therefore boots zeroes.
        # Use the same tables as x64 from this exact VICE tree.
        table = 'retrodep/embedded/c64dtvembedded.c'
        substitute(table, b'#include "c64rom.h"', b'#include "c64rom.h"\n'
                   b'#include "c64basic.h"\n#include "c64kernal.h"\n#include "c64chargen.h"')
        for part, symbol in (('BASIC', 'basic64_rom'), ('KERNAL', 'kernal64_rom'),
                             ('CHARGEN', 'chargen_rom')):
            prefix = f'C64_{part}_ROM_SIZE, '.encode()
            substitute(table, prefix + b'NULL }', prefix + symbol.encode() + b' }')
        # The PRG profile uses the embedded C64 fallback. There is no
        # external DTV flash filesystem to load or patch into the kernel.
        substitute('vice/src/c64dtv/c64dtv.c', b'flash_trap_init(c64dtv_flash_traps)',
                   b'flash_trap_init(NULL)')
        flash = 'vice/src/c64dtv/c64dtvflash.c'
        for line in (directory / flash).read_bytes().splitlines():
            if line.startswith(b'#define DTVROM_') and b'"dtvrom.bin"' in line:
                substitute(flash, line, line.replace(b'"dtvrom.bin"', b'""'))
    if name in ('vice_xvic', 'vice_xplus4', 'vice_xpet'):
        # Restoring a different CPU time is a discontinuity. Clocking
        # the destination through the gap can overflow the VIC cycle
        # accumulator or emit a huge burst of TED samples. Rebase both
        # sound clocks before replaying any chip registers and at finish.
        model = {'vice_xvic': 'vic20', 'vice_xplus4': 'plus4', 'vice_xpet': 'pet'}[name]
        substitute('vice/src/sound.c', b'''void sound_snapshot_finish(void)
{
    snddata.lastclk = maincpu_clk;''', b'''void sound_snapshot_finish(void)
{
    snddata.fclk = SOUNDCLK_CONSTANT(maincpu_clk);
    snddata.wclk = maincpu_clk;
    snddata.bufptr = 0;
    snddata.lastclk = maincpu_clk;''')
        token = (model + '_snapshot_read_module(s) < 0').encode()
        # The Libretro port uses a dedicated in-memory reader, bypassing
        # the similarly named per-machine filesystem snapshot readers.
        if name == 'vice_xpet':
            substitute('retrodep/snapshot_stream.c',
                       b'        || pet_snapshot_read_module(s) < 0',
                       b'        || (sound_snapshot_finish(), pet_snapshot_read_module(s) < 0)')
        else:
            substitute('retrodep/snapshot_stream.c',
                       b'if (maincpu_snapshot_read_module(s) < 0\r\n        || ' + token,
                       b'if (maincpu_snapshot_read_module(s) < 0) goto fail;\r\n'
                       b'    sound_snapshot_finish();\r\n    if (' + token)
    if name == 'vice_xplus4':
        # The TED audio registers live separately from the video register
        # array. Retain their bytes in the corresponding snapshot slots.
        ted = 'vice/src/plus4/ted-snapshot.c'
        substitute(ted, b'#include "ted-snapshot.h"',
                   b'#include "ted-snapshot.h"\n#include "ted-sound.h"')
        substitute(ted, b'if (SMW_B(m, ted.regs[i]) < 0) {', b'''uint8_t value = ted.regs[i];
        if (i >= 0x0e && i < 0x12) value = ted_sound_read(i);
        if (i == 0x12) value = (value & 0xfc) | (ted_sound_read(i) & 3);
        if (SMW_B(m, value) < 0) {''')
        token = b'ted.raster.blank = !(ted.regs[0x06] & 0x10);'
        substitute(ted, token, token + b'''
    for (i = 0x0e; i <= 0x12; i++) ted_sound_store(i, ted.regs[i]);''')
    if name == 'mednafen_lynx':
        # This route accepts only BS93 homebrew. Its default timers reload
        # at 1 MHz every 0x9e + 1 ticks and every 0x68 + 1 lines. Advertising
        # the rounded refresh rate makes the host overproduce 48 kHz PCM.
        # Keep the actual Mikie clocks unchanged.
        substitute('libretro.cpp', b'info->timing.fps            = 60.0;',
                   b'info->timing.fps            = 1000000.0 / (159 * 105);')
    if name == 'ep128emu_core':
        # The host clocks the 50 Hz session. Keep the native 20 ms
        # period if the optional wall-clock callback isn't available.
        main = 'core/main.cpp'
        substitute(main, b'retro_usec_t curr_frame_time = 0;',
                   b'retro_usec_t curr_frame_time = 1000000 / 50;')
        # This initial call announces the dummy machine before a cart
        # exists. AV info returns the actual machine's dimensions after
        # load. Keep all in-frame resolution changes and their checks.
        substitute(main, b'  core->change_resolution(core->currWidth,core->currHeight,environ_cb);',
                   b'  /* Initial geometry is read after content selection. */')
        # A partial acceptance or rejected batch must never cause an
        # unbounded loop or the replay of the first frames.
        substitute(main, b'  while (exp -= audio_batch_cb((int16_t*)audioBuffer, exp)) {}',
                   b'  if (exp > 0) audio_batch_cb((int16_t*)audioBuffer, exp);')
        # Blue has already been shifted into the low five bits. The 8-bit
        # input mask would throw away three of those bits (white -> #ffffc6).
        substitute('core/libretrodisp.cpp', b'((uint16_t(bi) >> 3) & 0xF8)',
                   b'((uint16_t(bi) >> 3) & 0x1F)')
        # The managed sink already buffers on its own clock. A second
        # 800-frame target gradually withholds 18 ms from its prefill.
        substitute('core/libretrosnd.cpp', b'int expectedLatencyFrames = 800;',
                   b'int expectedLatencyFrames = 0;')
    if name == '81':
        # The extracted tree has no .git directory. Avoid reading seven
        # bytes from the upstream generated empty eo_githash string.
        substitute('src/libretro.cpp', b'#define VERSION "1.0a"',
                   b'#define GIT_VERSION "' + commit[:10].encode() + b'"\n#define VERSION "1.0a"')
    if name == 'bluemsx':
        # This build needs no external firmware, mutable machine folders
        # or database scans. The official C-BIOS notice travels with it.
        embedded_cbios(directory)
        changes['rv_machines.c'] = digest(directory/'rv_machines.c')
        substitute('Makefile.libretro', b'OBJS += $(SOURCES_C:.c=.o)',
                   b'LDFLAGS += -Wl,--wrap=fopen\nOBJS += rv_machines.o $(SOURCES_C:.c=.o)')
        substitute('libretro.c', b'strcpy(properties->emulation.machineName, msx_type);',
                   b'''strcpy(properties->emulation.machineName,
       !strcmp(msx_type, "MSX") ? "MSX - C-BIOS" :
       !strcmp(msx_type, "MSX2") ? "MSX2 - C-BIOS" : msx_type);''')
    if name == 'crocods':
        # V1 SNA only. Check the dump size here too, including on state
        # restore, before the core reads a length from the snapshot.
        c = 'libretro.c'
        snap = 'crocods-core/snapshot.c'
        load = b'bool retro_load_game(const struct retro_game_info *info)\n{'
        substitute(c, load, b'''static bool rv_sna(const void *bytes, size_t size) {
    const unsigned char *p = bytes;
    return p && (size == 65792 || size == 131328) && !memcmp(p, "MV - SNA", 8)
        && p[16] == 1 && p[107] == (size - 256) / 1024 && !p[108];
}
''' + load + b'\n    if (!info || !rv_sna(info->data, info->size)) return false;')
        substitute(c, b'    LireSnapshotMem(&gb, (u8 *)data_);',
                   b'    if (size != retro_serialize_size() || !rv_sna(data_, size)) return false;\n'
                   b'    LireSnapshotMem(&gb, (u8 *)data_);')
        substitute(snap, b'    strcpy(SnapShot.Id, "MV - SNA");',
                   b'    _Static_assert(sizeof(SnapShot) == 256, "unexpected SNA size");\n'
                   b'    memset(&SnapShot, 0, sizeof SnapShot);\n'
                   b'    strcpy(SnapShot.Id, "MV - SNA");')
        substitute(snap, b'    buffer = (char *)malloc(*len);',
                   b'    buffer = (char *)malloc(*len);\n    if (!buffer) return NULL;')
        # Preserve the border ink and the actual AY registers. Otherwise
        # restored games lose their sound until their next PSG update.
        substitute(snap, b'    for (i = 0; i < 16; i++) {\r\n        SnapShot.InkData',
                   b'    for (i = 0; i < 17; i++) {\r\n        SnapShot.InkData')
        substitute(snap, b'        SnapShot.PsgData[ i ] = 0; // ( UBYTE )RegsPSG[ i ]; // On ne sauve pas les registres PSG',
                   b'        SnapShot.PsgData[i] = Read8912(core, i);')
        files = 'crocods-core/apps_autorun.c'
        substitute(files, b'        snapshot = (u8 *)malloc(snapshotLength);',
                   b'        snapshot = (u8 *)malloc(snapshotLength);\n        if (!snapshot) return;')
    if name == 'fuse':
        # The source archive has no .git. Avoid a fixed-length read
        # from the empty generated hash and identify the exact revision.
        substitute('src/libretro.c', b'#ifdef GIT_VERSION\nstatic char version[]',
                   b'#define GIT_VERSION "' + commit[:10].encode() + b'"\n'
                   b'#ifdef GIT_VERSION\nstatic char version[]')
    if name == 'vecx':
        # Initial geometry is read by the frontend after loading. Only
        # announce subsequent changes from inside retro_run.
        substitute('libretro.c', b'check_variables(void)', b'check_variables(bool notify)')
        substitute('libretro.c', b'   check_variables();\n#ifdef HAS_GPU',
                   b'   check_variables(false);\n#ifdef HAS_GPU')
        substitute('libretro.c', b'      check_variables();', b'      check_variables(true);')
        substitute('libretro.c', b'   environ_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &av_info);',
                   b'   if (notify) environ_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &av_info);')
        # Upstream counted a 16-bit write for every *8-bit* sound register
        # and omitted the latch and most of the noise register. Use one
        # manifest of pointer-free fields for size, store and restore. Never
        # persist host addresses. Reattach the two vector buffer pointers.
        buf = (directory/'vecx.c').read_bytes()
        start = buf.index(b'int vecx_statesz(void)')
        end = buf.index(b'/* update the snd chips internal registers', start)
        substitute('vecx.c', buf[start:end], b'''
#define RV_FIELD(x) { &(x), sizeof(x) }
static const struct { void *ptr; size_t n; } rv_state[] = {
    RV_FIELD(vecx_ram), RV_FIELD(newbankswitchOffset), RV_FIELD(bankswitchOffset), RV_FIELD(bankswitchstate),
    RV_FIELD(via_ora), RV_FIELD(via_orb), RV_FIELD(via_ddra), RV_FIELD(via_ddrb),
    RV_FIELD(via_t1on), RV_FIELD(via_t1int), RV_FIELD(via_t1c), RV_FIELD(via_t1ll),
    RV_FIELD(via_t1lh), RV_FIELD(via_t1pb7), RV_FIELD(via_t2on), RV_FIELD(via_t2int),
    RV_FIELD(via_t2c), RV_FIELD(via_t2ll), RV_FIELD(via_sr), RV_FIELD(via_srb),
    RV_FIELD(via_src), RV_FIELD(via_srclk), RV_FIELD(via_acr), RV_FIELD(via_pcr),
    RV_FIELD(via_ifr), RV_FIELD(via_ier), RV_FIELD(via_ca2), RV_FIELD(via_cb2h), RV_FIELD(via_cb2s),
    RV_FIELD(alg_rsh), RV_FIELD(alg_xsh), RV_FIELD(alg_ysh), RV_FIELD(alg_zsh),
    RV_FIELD(alg_jch0), RV_FIELD(alg_jch1), RV_FIELD(alg_jch2), RV_FIELD(alg_jch3),
    RV_FIELD(alg_jsh), RV_FIELD(alg_compare), RV_FIELD(alg_dx), RV_FIELD(alg_dy),
    RV_FIELD(alg_curr_x), RV_FIELD(alg_curr_y), RV_FIELD(alg_vectoring), RV_FIELD(alg_vector_color),
    RV_FIELD(alg_vector_x0), RV_FIELD(alg_vector_y0), RV_FIELD(alg_vector_x1), RV_FIELD(alg_vector_y1),
    RV_FIELD(alg_vector_dx), RV_FIELD(alg_vector_dy), RV_FIELD(vector_draw_cnt), RV_FIELD(vector_erse_cnt),
    RV_FIELD(vectors_set), RV_FIELD(vector_hash), RV_FIELD(fcycles), RV_FIELD(psgcycs), RV_FIELD(dacset)
};
#undef RV_FIELD
#define RV_COUNT (sizeof(rv_state)/sizeof(rv_state[0]))
int vecx_statesz(void) {
    size_t n = 1 + e6809_statesz() + sizeof(psg_t);
    for (size_t i = 0; i < RV_COUNT; ++i) n += rv_state[i].n;
    return n;
}
int vecx_serialize(char *dst, int size) {
    if (!dst || size != vecx_statesz()) return 0;
    *dst++ = vectors_draw != vectors_set;
    e6809_serialize(dst);
    dst += e6809_statesz();
    psg_t chip = {0};
    vecx_psg_state_save(&chip);
    memcpy(dst, &chip, sizeof chip);
    dst += sizeof chip;
    for (size_t i = 0; i < RV_COUNT; ++i) {
        memcpy(dst, rv_state[i].ptr, rv_state[i].n);
        dst += rv_state[i].n;
    }
    return 1;
}
int vecx_deserialize(char *src, int size) {
    if (!src || size != vecx_statesz() || (unsigned char)*src > 1) return 0;
    int bank = *src++;
    psg_t chip;
    memcpy(&chip, src + e6809_statesz(), sizeof chip);
    if (chip.rlatch >= 16) return 0;
    e6809_deserialize(src);
    src += e6809_statesz() + sizeof chip;
    vecx_psg_state_load(&chip);
    for (size_t i = 0; i < RV_COUNT; ++i) {
        memcpy(rv_state[i].ptr, src, rv_state[i].n);
        src += rv_state[i].n;
    }
    vectors_draw = vectors_set + bank * VECTOR_CNT;
    vectors_erse = vectors_set + (1 - bank) * VECTOR_CNT;
    return vector_draw_cnt >= 0 && vector_draw_cnt < VECTOR_CNT &&
           vector_erse_cnt >= 0 && vector_erse_cnt <= VECTOR_CNT && psgcycs < 8;
}

''')
        substitute('vecx.c', b'      vectors_draw[vector_draw_cnt].x0 = x0;',
                   b'      if (vector_draw_cnt >= VECTOR_CNT) return;\n'
                   b'      vectors_draw[vector_draw_cnt].x0 = x0;')
    if name == 'fake08':
        # Libretro may receive only in-memory content. Keep the four
        # cartridge-local data banks in SAVE_RAM instead of host files.
        # Explicit key lengths, no serialized pointers or path lookups.
        vm, api = 'source/vm.cpp', 'platform/libretro/libretro.cpp'

        def section(file, start, end, replacement):
            buf = (directory/file).read_bytes()
            pos = buf.index(start)
            substitute(file, buf[pos:buf.index(end, pos)], replacement)

        substitute('source/vm.h', b'void deserializeLuaState(', b'''unsigned char rv_banks[4][321]{};
    int rv_active = -1;
    void rv_flush();
    bool deserializeLuaState(''')
        section(vm, b'bool Vm::vm_cartdata(', b'fix32 Vm::vm_dget(', b'''
void Vm::rv_flush() {
    if (rv_active >= 0) memcpy(rv_banks[rv_active], _memory->data + 0x5e00, 256);
}

bool Vm::vm_cartdata(string key) {
    if (key.empty() || key.size() > 64) return false;
    rv_flush();
    int slot = -1;
    bool found = false;
    for (int i = 0; i < 4; ++i) {
        const unsigned char *k = rv_banks[i] + 256;
        if (!k[0] && slot < 0) slot = i;
        if (k[0] == key.size() && !memcmp(k+1, key.data(), key.size())) {
            slot = i;
            found = true;
            break;
        }
    }
    if (slot < 0) return false;
    rv_active = slot;
    unsigned char *b = rv_banks[slot];
    if (!found) {
        memset(b, 0, 321);
        b[256] = key.size();
        memcpy(b+257, key.data(), key.size());
    }
    memcpy(_memory->data + 0x5e00, b, 256);
    return found;
}

''')
        substitute(vm, b'    _cartdataKeyCount = 0;', b'    rv_flush(); rv_active = -1;\n    _cartdataKeyCount = 0;')
        # The upstream function is present but its call is commented
        # out. Without it eris tries to serialize the native API itself.
        section(vm, b'    // Push the eris.init_persist_all', b'    return true;\n}\n\nint panic_hook', b'''
    lua_getglobal(luaState, "eris");
    lua_getfield(luaState, -1, "init_persist_all");
    if (lua_pcall(luaState, 0, 0, 0)) {
        lua_pop(luaState, 2);
        return false;
    }
    lua_pop(luaState, 1);
''')
        substitute(vm, b'    _initializeLuaState(_luaState);',
                   b'    if (!_initializeLuaState(_luaState)) std::abort();')
        substitute('source/p8GlobalLuaFunctions.h', b'    _G[k] = v\n  end\nend',
                   b'    _G[k] = v\n  end\n  rawset(debug.getregistry(), "__PICO8_SANDBOX", __cart_sandbox)\nend')
        # Keep the serialized Lua graph bounded and propagate eris failures.
        substitute(vm, b'    memcpy(dest, result, len);',
                   b'    if (!result || !len || len > 1024*1024) { lua_pop(_luaState, 2); return 0; }\n'
                   b'    memcpy(dest, result, len);')
        substitute(vm, b'void Vm::deserializeLuaState(', b'bool Vm::deserializeLuaState(')
        substitute(vm, b'std::string e = lua_tostring(_luaState, -1);\n\t\tlua_pop(_luaState, 1);\n\t\treturn 0;\n\t}\n\n\tsize_t len;',
                   b'fprintf(stderr, "Cannot serialize cartridge: %.160s\\n", lua_tostring(_luaState,-1));\n'
                   b'        lua_pop(_luaState, 2);\n        return 0;\n    }\n\n    size_t len;')
        substitute(vm, b'lua_pop(_luaState, 1);\n\t\treturn;\n\t}\n\tlua_pop(_luaState, 1);\n}',
                   b'lua_pop(_luaState, 2);\n\t\treturn false;\n\t}\n\tlua_pop(_luaState, 1);\n\treturn true;\n}')
        section(api, b'    //TODO: improve this so slower hardware', b'    uint8_t currKDown', b'    input_poll_cb();\n')
        substitute(api, b'    _vm->Step();', b'    _vm->Step();\n    _vm->rv_flush();')
        section(api, b'EXPORT size_t retro_serialize_size()', b'EXPORT void retro_cheat_reset', b'''
// Fixed layout for this exact build. Do not deserialize the upstream
// variable-size legacy format. Include the entire mixer, not just music.
#include <type_traits>
static_assert(std::is_trivially_copyable<audioState_t>::value, "mixer has changed");
constexpr size_t stateBytes = 16 + 4*321 + sizeof(PicoRam) + sizeof(audioState_t) + LUASTATEBUFFSIZE;
EXPORT size_t retro_serialize_size() { return stateBytes; }

EXPORT bool retro_serialize(void *data, size_t size) {
    if (!_vm || !data || size != stateBytes) return false;
    size_t n = _vm->serializeLuaState(luaStateBuffer);
    if (!n || n > LUASTATEBUFFSIZE) return false;
    unsigned char *out = static_cast<unsigned char*>(data);
    memset(out, 0, size);
    memcpy(out, "RVF8", 4);
    out[4] = _vm->rv_active + 1;
    out[5] = frame & 1;
    memcpy(out + 8, &n, sizeof n);
    out += 16;
    _vm->rv_flush();
    memcpy(out, _vm->rv_banks, 4*321);
    out += 4*321;
    memcpy(out, _memory->data, sizeof(PicoRam));
    out += sizeof(PicoRam);
    memcpy(out, _audio->getAudioState(), sizeof(audioState_t));
    memcpy(out + sizeof(audioState_t), luaStateBuffer, n);
    return true;
}

EXPORT bool retro_unserialize(const void *data, size_t size) {
    if (!_vm || !data || size != stateBytes) return false;
    const unsigned char *in = static_cast<const unsigned char*>(data);
    if (memcmp(in, "RVF8", 4) || in[4] > 4 || in[5] > 1) return false;
    size_t n;
    memcpy(&n, in + 8, sizeof n);
    if (!n || n > LUASTATEBUFFSIZE) return false;
    if (!_vm->deserializeLuaState(reinterpret_cast<const char*>(in+size-LUASTATEBUFFSIZE), n)) return false;
    _vm->rv_active = in[4] - 1;
    frame = in[5];
    in += 16;
    memcpy(_vm->rv_banks, in, 4*321);
    in += 4*321;
    memcpy(_memory->data, in, sizeof(PicoRam));
    in += sizeof(PicoRam);
    memcpy(_audio->getAudioState(), in, sizeof(audioState_t));
    return true;
}

''')
        section(api, b'    auto containingDir = getDirectory(info->path);', b'    if (info->size > 0)',
                b'    if (!info->data || !info->size) return false;\n')
        substitute(api, b'void *retro_get_memory_data(unsigned id)\n{\n    //move cart data saving to here?\n    return nullptr;',
                   b'void *retro_get_memory_data(unsigned id)\n{\n'
                   b'    return _vm && id == RETRO_MEMORY_SAVE_RAM ? _vm->rv_banks : nullptr;')
        substitute(api, b'size_t retro_get_memory_size(unsigned id)\n{\n    return 0;',
                   b'size_t retro_get_memory_size(unsigned id)\n{\n'
                   b'    return _vm && id == RETRO_MEMORY_SAVE_RAM ? sizeof(_vm->rv_banks) : 0;')
    if name == 'bsnes-jg':
        # RetroVault reads the initial geometry from retro_get_system_av_info
        # after load. Only report subsequent changes within retro_run.
        substitute('libretro/libretro.cpp',
                   b'    // Refresh geometry\n    struct retro_system_av_info avinfo;',
                   b'    if (first_run) return;\n    struct retro_system_av_info avinfo;')
        # This adapter calls log_cb unconditionally, including on the first
        # controller connection. The frontend may decline the variadic API.
        substitute('libretro/libretro.cpp', b'static retro_log_printf_t log_cb = NULL;', b'''#include <cstdarg>
static void rv_log(enum retro_log_level level, const char *format, ...) {
    if (level < RETRO_LOG_WARN) return;
    va_list args;
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
}
static retro_log_printf_t log_cb = rv_log;''')
        substitute('libretro/libretro.cpp', b'log_cb(retro_log_level(level), text.c_str());',
                   b'log_cb(retro_log_level(level), "%s", text.c_str());')
        # RV supplies one gamepad. Without an explicit port-two assignment
        # controllerPort2.device is null on the first latch of both pads.
        substitute('libretro/libretro.cpp', b'    Bsnes::power();', b'''    Bsnes::power();
    Bsnes::setInputSpec({1, Bsnes::Input::Device::Unconnected, nullptr, nullptr});''')
    if name == 'irogb':
        # Do not make a frontend round-trip for each of 23,040 pixels.
        frontend = 'src/frontend/libretro/frontend.cpp'
        substitute(frontend, b'  std::transform(frame.begin(), frame.end(), frame.begin(),',
                   b'  const bool mono = !gbc->get_sys().cgb_mode && get_flag_option(irogb_monochrome_dmg_opt);\n'
                   b'  std::transform(frame.begin(), frame.end(), frame.begin(),')
        substitute(frontend, b'    const bool is_cgb = gbc->get_sys().cgb_mode;\n\n'
                   b'    if (!is_cgb && get_flag_option(irogb_monochrome_dmg_opt)) {',
                   b'    if (mono) {')
        # This port only publishes V2 declarations. Supply the same options
        # over the legacy interface with the upstream defaults first.
        header = (directory/'includes/frontend/libretro/libretro_opts.h').read_text()
        require(re.findall(r'\.key\s*=\s*"(irogb_\w+)"', header) ==
                ['irogb_bios', 'irogb_big_step', 'irogb_monochrome_dmg'], 'IroGB keys changed')
        substitute('src/frontend/libretro/libretro_host.cpp',
                   b'callbacks.environ_cb(RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2, (void *)&irogb_opts);',
                   b'''static const retro_variable options[] = {
      {"irogb_bios", "Boot ROM; auto|dmg|cgb|none"},
      {"irogb_big_step", "Big step; disabled|enabled"},
      {"irogb_monochrome_dmg", "Monochrome DMG; disabled|enabled"},
      {nullptr, nullptr}
  };
  callbacks.environ_cb(RETRO_ENVIRONMENT_SET_VARIABLES, (void *)options);''')
    if name == 'parallel_n64':
        # The software-only build omits the OpenGL options group, including
        # the Angrylion thread selector. Use its synchronous "off" path
        # instead of spawning a host-dependent worker pool on a missing key.
        substitute('libretro/libretro.c',
                   b'      angrylion_set_synchronous(0);\n      angrylion_set_threads(0);',
                   b'      angrylion_set_synchronous(1);')
    if name == 'noods':
        # D1 owns all persistence. An undetected cartridge can be initialized
        # from a previously retained exact chip size before the first frame.
        # For a new game, keep NooDS's normal command-based chip detection.
        port = 'src/libretro/libretro.cpp'
        cart = 'src/cartridge.cpp'
        header = 'src/cartridge.h'
        state = 'src/libretro/savestate.cpp'
        body = (directory/cart).read_bytes()
        substitute(cart, body[body.index(b'    // Attempt to load the ROM\'s save'):
                              body.index(b'void Cartridge::loadRomSection')],
                   b'    return true;\n}\n\n')
        substitute(cart, body[body.index(b'void Cartridge::writeSave()'):
                              body.index(b'void Cartridge::trimRom()')],
                   b'void Cartridge::writeSave() {}\n\n')
        substitute(cart, b'memcpy(newSave, save, saveSize * sizeof(uint8_t));',
                   b'if (saveSize) memcpy(newSave, save, saveSize * sizeof(uint8_t));')
        substitute(header, b'class CartridgeNds: public Cartridge {\npublic:', b'''class CartridgeNds: public Cartridge {
public:
    size_t managedSize(unsigned requested) {
        if (requested) {
            bool allowed = false;
            for (auto bytes: saveSizes) if (bytes == requested) allowed = true;
            if (!allowed) return 0;
            if (saveSize == -1) detectSaveSize();
            if (saveSize == -1) resizeSave(requested, false);
            if (saveSize != (int)requested) return 0;
        }
        return saveSize > 0 && save ? saveSize : 0;
    }
    uint8_t *managedData() { return save; }''')
        substitute(port, b'size_t retro_get_memory_size(unsigned id)\n{', b'''size_t retro_get_memory_size(unsigned id)
{
  if ((id & 255) == RETRO_MEMORY_SAVE_RAM && core)
    return core->cartridgeNds.managedSize(id >> 8);''')
        substitute(port, b'void* retro_get_memory_data(unsigned id)\n{', b'''void* retro_get_memory_data(unsigned id)
{
  if ((id & 255) == RETRO_MEMORY_SAVE_RAM && core)
    return core->cartridgeNds.managedSize(id >> 8) ? core->cartridgeNds.managedData() : nullptr;''')
        # States include the save chip (up to 8 MiB) as well as system
        # memory. Bound the payload and refuse a truncated or wrong-size chip.
        substitute(port, b'return 1024 * 1024 * 8;', b'return 1024 * 1024 * 16;')
        substitute('src/memfile.h', b'        bool opened() const', b'''        bool good() const { return stream.good(); }
        void reject() { stream.setstate(std::ios::failbit); }
        long written() { return static_cast<long>(stream.tellp()); }
        bool opened() const''')
        substitute(state, b'  file.read(data, size, 1);\n\n  return true;', b'''  long written = file.written();
  if (written < 8 || size_t(written) > size) return false;
  memset(data, 0, size);
  file.read(data, written, 1);
  return file.good();''')
        substitute(state, b'if (size == 0) return false;', b'if (size < 8) return false;')
        for system in (b'Nds', b'Gba'):
            start = b'void Cartridge' + system + b'::loadState(MemFile &file) {\n'
            substitute(cart, start + b'    // Read state data from the file\n'
                       b'    fread(&saveSize, sizeof(saveSize), 1, file);',
                       start + b'''    int recorded = -1;
    fread(&recorded, sizeof(recorded), 1, file);
    if (!file.good() || recorded != saveSize || (saveSize > 0 && !save)) {
        file.reject();
        return;
    }''')
            check = b'  core->cartridge' + system + b'.loadState(file);'
            substitute(state, check, check + b'\n  if (!file.good()) return false;')
        substitute(state, b'  core->loadState(file);\n\n  return true;', b'  core->loadState(file);\n  return file.good();')
    if name in ('skyemu', 'doublecherrygb'):
        bridge = V2_FRONTEND
        if name == 'doublecherrygb':
            # Single-player with network components excluded at compile time.
            # Neither cartridge path supplies initial RAM. Never expose
            # uninitialized allocator memory in a new game's battery file.
            substitute('gb_core/rom.cpp', b'sram=(byte*)malloc(get_sram_size());',
                       b'sram=(byte*)calloc(get_sram_size(), 1);\r\n\tif (!sram) return false;')
            table = 'libretro/libretro_core_options.h'
            old = (directory/table).read_bytes()
            substitute(table, old, cherry_options(old))
            # The one-player initialization sets 160×144 before the frontend
            # reads the initial geometry. Only publish *later* changes.
            substitute('libretro/inline/inline_options_functions.h',
                       b'            already_checked_options = true;\n'
                       b'            environ_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &my_av_info);',
                       b'            already_checked_options = true;')
            substitute('libretro/inline/inline_functions.h',
                       b'    environ_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &my_av_info);',
                       b'    if (!is_first_options_check) environ_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, &my_av_info);')
            # The normal cartridge path fixes one screen and 1x scaling.
            # Keep the full upstream ceiling for a grid (rejected by D1).
            for dimension in (b'width = base_w', b'height = base_h'):
                maximum = b'info->geometry.max_' + dimension
                substitute('libretro/libretro.cpp', maximum + b' * max_gbs;',
                           maximum + b' * (screen_count == 1 ? 1 : max_gbs);')
            substitute('Makefile.common', b'ifeq ($(filter $(platform), ps2 vita),)',
                       b'SOURCES_C += $(CORE_DIR)/rv_frontend.c\nifeq (0,1)')
            substitute('libretro/libretro.cpp', b'void retro_set_environment(retro_environment_t cb)',
                       b'extern "C" void rv_bind_environment(retro_environment_t cb)')
            bridge = bridge.replace(b'#include <libretro.h>', b'#include <DoubleCherryEngine/libretro.h>')
            bridge = bridge.replace(b'RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2_INTL:',
                                    b'RETRO_ENVIRONMENT_SET_CORE_OPTIONS_V2:')
            bridge = bridge.replace(b'((struct retro_core_options_v2_intl *)data)->us', b'data')
        file = directory/'rv_frontend.c'
        with file.open('xb') as output:
            output.write(bridge)
        changes[file.name] = digest(file)
    if name == 'meteor':
        # Meteor emits one stereo pair per call. Accumulate them on the
        # native frame thread and deliver every pair through the worker's
        # existing bounded batch interface. Never carry PCM across frames.
        path = 'libretro/libretro.cpp'
        substitute(path, b'retro_audio_sample_t pretro_sample;', b'''static retro_audio_sample_batch_t submit;
static int16_t audio[1024 * 2];
static size_t pending;
static void flush_samples() {
    if (pending) submit(audio, pending);
    pending = 0;
}
static void append_sample(int16_t left, int16_t right) {
    audio[2 * pending] = left;
    audio[2 * pending + 1] = right;
    if (++pending == 1024) flush_samples();
}
retro_audio_sample_t pretro_sample = append_sample;''')
        substitute(path, b'void retro_set_audio_sample(retro_audio_sample_t audio_sample) { pretro_sample = audio_sample; }',
                   b'void retro_set_audio_sample(retro_audio_sample_t) {}')
        substitute(path, b'void retro_set_audio_sample_batch(retro_audio_sample_batch_t) {}',
                   b'void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { submit = cb; }')
        substitute(path, b'\tAMeteor::Run(10000000); // We emulate until VBlank.',
                   b'\tAMeteor::Run(10000000);\n\tflush_samples();')
        substitute(path, b'first_run = true;', b'if (!submit) return false;\n\tpending = 0;\n\tfirst_run = true;')
        # Upstream dispatches only the indexed bitmap mode. Reuse its affine
        # coordinates, clipping, priority, mosaic and high object bank for
        # the two BGR555 bitmap modes. Mode 3 ignores the frame-select bit.
        screen = 'ameteor/source/graphics/screen.cpp'
        layer = 'ameteor/source/graphics/bglayer.cpp'
        substitute(screen, b'case 4: // bg2 only in mode 4 (bitmap 256)',
                   b'case 3: case 4: case 5: // BG2 bitmap')
        substitute(screen, b'm_dispcnt & (0x1 << 4));',
                   b'm_dispcnt & (0x1 << 4), m_dispcnt & 7);')
        for file in (layer, 'ameteor/include/ameteor/graphics/bglayer.hpp'):
            substitute(file, b'int16_t dmy, bool frame1)', b'int16_t dmy, bool frame1, unsigned mode)')
        substitute(layer, b'GetRealAddress(frame1 ?', b'GetRealAddress(mode != 3 && frame1 ?')
        segment = (directory/layer).read_bytes()
        start = segment.index(b'void BgLayer::DrawLine4')
        prefix = segment[start:segment.index(b'intY = curY >> 8;', start)]
        substitute(layer, prefix + b'intY = curY >> 8;',
                   prefix + b'''intY = curY >> 8;
                if (mode != 4) {
                    const unsigned width = mode == 3 ? 240 : 160;
                    const unsigned height = mode == 3 ? 160 : 128;
                    if ((unsigned)intX < width && (unsigned)intY < height) {
                        const unsigned byte = 2 * (intY * width + intX);
                        *ptr = 0x8000 | pChar[byte] | (pChar[byte + 1] << 8);
                    }
                    continue;
                }''')
    if name == 'melonds':
        # Single DS cartridge, interpreter and software output. The
        # caller owns all persistent storage. Homebrew without an SPI
        # chip has no battery. Reject unsupported NAND configurations.
        cart = 'src/NDSCart.cpp'
        header = 'src/NDSCart.h'
        port = 'src/libretro/libretro.cpp'
        virtual = b'    virtual ~CartCommon();'
        substitute(header, virtual, virtual + b'''
    virtual void* saveData() { return nullptr; }
    virtual size_t saveBytes() { return 0; }''')
        accessible = b'class CartRetail : public CartCommon\n{\npublic:'
        substitute(header, accessible, accessible + b'''
    void* saveData() override { return SRAM; }
    size_t saveBytes() override { return SRAMLength; }''')
        substitute(cart, b'CartCommon* Cart;', b'''CartCommon* Cart;
void* directData() { return Cart ? Cart->saveData() : nullptr; }
size_t directBytes() { return Cart ? Cart->saveBytes() : 0; }''')
        substitute(cart, b'    CartInserted = true;', b'''    if (CartIsDSi || romparams.SaveMemType > 7) return false;
    CartInserted = true;''')
        raw = (directory/cart).read_bytes()
        lo = raw.index(b'    FILE* f = Platform::OpenFile(path, "rb");', raw.index(b'void CartRetail::LoadSave('))
        end = b'    NDSCart_SRAMManager::Setup(path, SRAM, SRAMLength);'
        substitute(cart, raw[lo:raw.index(end, lo)+len(end)], b'    SRAMFileDirty = false;')
        for indent in (8, 4):
            substitute(cart, b'\n' + b' '*indent + b'NDSCart_SRAMManager::RequestFlush();', b'')
        lo = raw.index(b'    if (SRAMLength != oldlen)')
        substitute(cart, raw[lo:raw.index(b'    if (SRAMLength)\n', lo)], b'''    if (SRAMLength != oldlen)
    {
        SRAMLength = oldlen;
        file->Error = true;
        return;
    }
''')
        substitute(port, b'   NDSCart_SRAMManager::Flush();', b'')
        raw = (directory/port).read_bytes()
        lo = raw.index(b'   char game_name[256];')
        substitute(port, raw[lo:raw.index(b'   GPU::InitRenderer(false);', lo)],
                   b'   save_path.clear();\n')
        substitute(port, b'#include "NDSCart_SRAMManager.h"',
                   b'namespace NDSCart { void* directData(); size_t directBytes(); }')
        for fn, kind, call in [('void *retro_get_memory_data', 'void*', 'directData'),
                               ('size_t retro_get_memory_size', 'size_t', 'directBytes')]:
            line = fn.encode() + b'(unsigned type)\n{'
            substitute(port, line, line + b'\n   if (type == RETRO_MEMORY_SAVE_RAM) return NDSCart::'
                       + call.encode() + b'();')
        for arg in (b'data, size, true', b'(void*)data, size, false'):
            snippet = (b'new Savestate(' + arg + b');\n      NDS::DoSavestate(savestate);\n'
                       b'      delete savestate;\n\n      return true;')
            substitute(port, snippet, snippet.replace(
                b'NDS::DoSavestate(savestate);',
                b'bool ok = !savestate->Error && NDS::DoSavestate(savestate) && !savestate->Error;'
            ).replace(b'return true;', b'return ok;'))
    if name == 'ardens':
        substitute('CMakeLists.txt', b'git_describe(ARDENS_VERSION)',
                   b'set(ARDENS_VERSION "rv-' + commit[:10].encode() + b'")')
        # Plain ATmega32U4 HEX only. The emulated EEPROM is persistent,
        # while the optional external FX flash is outside this profile.
        port = 'src/libretro_core/libretro_impl.cpp'
        code = (directory/port).read_bytes()
        path = code[code.index(b'    if(!func_env(RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY'):
                    code.index(b'    arduboy = std::make_unique')]
        substitute(port, path, b'    save_path = nullptr;\n')
        substitute(port, b'    save_buf.resize(SAVE_RAM_BYTES);', b'')
        substitute(port, b'info->valid_extensions = "hex|arduboy";', b'info->valid_extensions = "hex";')
        substitute(port, b'info->block_extract = true;', b'info->block_extract = false;')
        start = code.index(b'    case RETRO_MEMORY_SAVE_RAM:')
        block = code[start:code.index(b'    case RETRO_MEMORY_VIDEO_RAM:', start)]
        substitute(port, block, b'    case RETRO_MEMORY_SAVE_RAM:\n        return arduboy->core_state.cpu.eeprom.data();\n')
        substitute(port, b'return SAVE_RAM_BYTES;', b'return arduboy->core_state.cpu.eeprom.size();')
        # Input descriptors are optional hints. The port uses joypad
        # callbacks directly even when the host supplies its own names.
        start = code.index(b'    if(!func_env(RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS')
        block = code[start:code.index(b'    if(!game ||', start)]
        substitute(port, block, b'    func_env(RETRO_ENVIRONMENT_SET_INPUT_DESCRIPTORS, INPUT_DESCS);\n')
    if name in ('bsnes', 'bsnes_hd_beta'):
        # Upstream uses sidecar files in the content directory. The D1
        # mount is read-only. Expose the cartridge's live save RAM and
        # refuse boards with separate persistent chips or extra slots.
        port = 'bsnes/target-libretro/libretro.cpp'
        substitute('bsnes/sfc/cartridge/cartridge.hpp', b'  WritableMemory ram;',
                   b'  WritableMemory ram;\n  auto directSave(void*&, size_t&) -> bool;')
        substitute('bsnes/sfc/cartridge/cartridge.cpp', b'Cartridge cartridge;', b'''Cartridge cartridge;

auto Cartridge::directSave(void*& p, size_t& bytes) -> bool {
  p = nullptr;
  bytes = 0;
  if (has.ICD || has.MCC || has.Event || has.SA1 || has.SuperFX || has.ARMDSP ||
      has.HitachiDSP || has.NECDSP || has.EpsonRTC || has.SharpRTC ||
      has.SPC7110 || has.OBC1 || has.MSU1 || has.GameBoySlot ||
      has.BSMemorySlot || has.SufamiTurboSlotA || has.SufamiTurboSlotB) return false;
  if (auto node = board["memory(type=RAM,content=Save)"]) {
    if (auto info = game.memory(node)) {
      if (!info->nonVolatile) return true;
      if (!ram.data() || !ram.size() || ram.size() != info->size) return false;
      p = ram.data();
      bytes = ram.size();
      return true;
    }
  }
  return ram.size() == 0;
}

auto directSave(void*& p, size_t& bytes) -> bool {
  return cartridge.directSave(p, bytes);
}''')
        start = b'bool retro_load_game(const retro_game_info *game)'
        substitute(port, start, b'''namespace SuperFamicom {
  auto directSave(void*&, size_t&) -> bool;
}
static void* direct_data() {
    void* p = nullptr;
    size_t bytes = 0;
    return emulator->loaded() && SuperFamicom::directSave(p, bytes) ? p : nullptr;
}
''' + start)
        after_load = b'program->base_name = string(game->path);\n\n\tprogram->load();'
        substitute(port, after_load, after_load + b'''
    void* p = nullptr;
    size_t bytes = 0;
    if (!emulator->loaded() || !SuperFamicom::directSave(p, bytes)) {
        emulator->unload();
        return false;
    }''')
        substitute(port, b'\tprogram->save();\n\temulator->unload();', b'\temulator->unload();')
        # Always resolve the pointer anew after state deserialization.
        substitute(port, b'''void *retro_get_memory_data(unsigned id)
{
	return nullptr;
}

size_t retro_get_memory_size(unsigned id)
{
	return 0;
}''', b'''void *retro_get_memory_data(unsigned id) {
    return id == RETRO_MEMORY_SAVE_RAM ? direct_data() : nullptr;
}

size_t retro_get_memory_size(unsigned id) {
    void* p = nullptr;
    size_t bytes = 0;
    return id == RETRO_MEMORY_SAVE_RAM && emulator->loaded() &&
        SuperFamicom::directSave(p, bytes) ? bytes : 0;
}''')
    if name == 'bsnes':
        # Keep Mode 7 at native scale. The previous ceiling was sized for
        # the optional 8x renderer. Hi-res and interlace still fit at 2x.
        port = 'bsnes/target-libretro/libretro.cpp'
        substitute(port, b'if (val >= 1 && val <= 8)', b'if (val == 1)')
        substitute(port, b'VIDEO_WIDTH << 3;  // 8x 256 for hd mode 7', b'VIDEO_WIDTH << 1;')
        substitute(port, b'VIDEO_HEIGHT << 3;  // 8x 240', b'VIDEO_HEIGHT << 1;')
    if name == 'bsnes_hd_beta':
        substitute('bsnes/target-libretro/GNUmakefile',
                   b'out/bsnes_hd_beta_libretro.so -shared $(objects) -Wl,--no-undefined -Wl,--version-script=target-libretro/link.T -lgomp',
                   b'out/bsnes_hd_beta_libretro.so -shared $(objects) -Wl,--no-undefined,--version-script=target-libretro/link.T,-z,now,-z,relro,-z,noexecstack')
    if name == 'tgbdual':
        # This port reads options twice during load, before it even
        # populates the initial AV information. Publish only from run.
        port = 'libretro/libretro.cpp'
        substitute(port, b'static void check_variables(void)',
                   b'static void check_variables(bool running = false)')
        substitute(port, b'if (my_av_info)\n   {', b'if (my_av_info && running)\n   {')
        substitute(port, b'check_variables();\n\n   input_poll_cb();',
                   b'check_variables(true);\n\n   input_poll_cb();')
    if name == 'mednafen_snes':
        # Old nall defined its own global overloads of the strl family.
        # Give these local names to avoid colliding with glibc.
        for header in ('base', 'strl', 'utility', 'split'):
            path = 'mednafen/snes/src/lib/nall/string/' + header + '.hpp'
            code = (directory/path).read_bytes()
            substitute(path, code, re.sub(rb'\b(strlcpy|strlcat)\b', rb'nall_\1', code))
        # Expose cartridge RAM to the save broker. Do not let this old
        # port open its own sidecars, even on load or teardown. The
        # standalone core represents an unmapped region by unsigned -1.
        substitute('mednafen/snes/interface.cpp',
                   b'  if(!SaveLoadMemory(true))\n  {\n   Cleanup();\n   return(0);\n  }',
                   b'  // Battery reads belong to the save broker.')
        substitute('mednafen/snes/interface.cpp', b'  SaveLoadMemory(false);',
                   b'  // Battery writes belong to the save broker.')
        # MDFN_Surface owns both pixel formats and frees the selected
        # buffer in its destructor. Freeing it again crashes retro_deinit.
        substitute('libretro.cpp', b'''#if defined(WANT_32BPP)
      if (surf->pixels)
         free(surf->pixels);
#elif defined(WANT_16BPP)
      if (surf->pixels16)
         free(surf->pixels16);
#endif
      delete surf;''', b'      delete surf;')
        substitute('libretro.cpp', b'   memcpy(data,st.data,size);',
                   b'''   if (!st.data || st.len != size) ret = false;
   if (ret) memcpy(data,st.data,size);''')
        for fn, value in ((b'void *retro_get_memory_data', b'data()'),
                          (b'size_t retro_get_memory_size', b'size()')):
            signature = fn + b'(unsigned type)\n{'
            substitute('libretro.cpp', signature,
                       signature + b'''
   if (type == RETRO_MEMORY_SAVE_RAM && SNES::memory::cartram.size() != -1U
       && SNES::memory::cartram.size() != 0)
      return SNES::memory::cartram.''' + value + b';')
    if name == 'jollycv':
        port = 'libretro/libretro.c'
        # The fourth keypad button incorrectly tested Y a second time.
        y = (b'RETRO_DEVICE_ID_JOYPAD_Y)) {\n        if (input_state_cb(0, '
             b'RETRO_DEVICE_JOYPAD, 0, RETRO_DEVICE_ID_JOYPAD_L2))\n            b |= MYV_INPUT_8;')
        substitute(port, y, y.replace(b'JOYPAD_Y', b'JOYPAD_X'))
        # This frontend does not advertise the optional variadic log API.
        substitute(port, b'static retro_log_printf_t log_cb = NULL;', b'''#include <stdarg.h>
static void rv_log(enum retro_log_level level, const char *format, ...) {
    va_list args;
    va_start(args, format);
    vfprintf(stderr, format, args);
    va_end(args);
}
static retro_log_printf_t log_cb = rv_log;''')
        substitute(port, b'log_cb(level, outbuf);', b'log_cb(level, "%s", outbuf);')
        substitute(port, b'if (extptr != NULL)', b'if (extptr && strlen(extptr + 1) == 3)')
        substitute(port, b'    memcpy(romdata, info->data, info->size);',
                   b'    if (!romdata) return false;\n    memcpy(romdata, info->data, info->size);')
        substitute('src/jcv_myvision.c', b'return romdata[addr];',
                   b'return addr < romsize ? romdata[addr] : 0xff;')
    if name == 'bnes':
        rule = b'$(cpp) -o $@ -shared $(libnes_objects) -Wl,--no-undefined -Wl,--version-script=link.T'
        substitute('Makefile', rule, rule + b' -Wl,-z,relro,-z,now,-z,noexecstack')
        # This port pre-dates full-frame audio batches. Hand the worker
        # the same resampled stereo pairs and negotiate RGB565 explicitly.
        port = 'libretro/libretro.cpp'
        substitute(port, b'   retro_audio_sample_t audio_cb;', b'''   retro_audio_sample_t audio_cb;
   retro_audio_sample_batch_t batch;
   size_t pending;
   int16_t sound[2048];
   void send_audio() {
      if (pending) batch(sound, pending);
      pending = 0;
   }''')
        substitute(port, b'audio_cb(samples[0], samples[0]);', b'''if (batch) {
            sound[pending * 2] = sound[pending * 2 + 1] = samples[0];
            if (++pending == 1024) send_audio();
         } else audio_cb(samples[0], samples[0]);''')
        substitute(port, b'retro_set_audio_sample_batch(retro_audio_sample_batch_t) {}',
                   b'retro_set_audio_sample_batch(retro_audio_sample_batch_t cb) { libretro.batch = cb; }')
        substitute(port, b'libretro.run();', b'libretro.run(); libretro.send_audio();')
        substitute(port, b'   libretro.loadCartridge(', b'''   enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_RGB565;
   if (!libretro.environ_cb(RETRO_ENVIRONMENT_SET_PIXEL_FORMAT, &fmt)) return false;
   libretro.loadCartridge(''')
        substitute(port, b'color & 0xf80000) >> 9', b'color & 0xf80000) >> 8')
        substitute(port, b'color & 0x00f800) >> 6', b'color & 0x00fc00) >> 5')
        substitute(port, b'geom = { 256, 240, 256, 240 }', b'geom = { 256, 240, 256, 240, 4.0f / 3 }')
        # bNES silently falls back to mapper zero for unknown boards and
        # ignores its battery flag. Refuse unsupported images and map the
        # optional 8 KiB NROM battery at $6000 through $7FFF.
        substitute(port, b'   enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_RGB565;', b'''
   if (!info || !info->data || info->size < 16) return false;
   const uint8_t *header = (const uint8_t *)info->data;
   if (memcmp(header, "NES\\x1a", 4) || (header[6] & 4) || (header[7] & 12)
       || !header[4] || info->size != 16u + 16384u * header[4] + 8192u * header[5])
       return false;
   switch ((header[6] >> 4) | (header[7] & 0xf0)) {
      case 0: case 1: case 2: case 3: case 4: case 5: case 7: case 9: case 10:
      case 16: case 21: case 23: case 24: case 25: case 26: case 34: case 66:
      case 69: case 85: break;
      default: return false;
   }
   enum retro_pixel_format fmt = RETRO_PIXEL_FORMAT_RGB565;''')
        substitute('nes/cartridge/ines.cpp', b'  switch(mapper) {',
                   b'  if (!mapper && (data[6] & 2)) prgram = 8192;\n  switch(mapper) {')
        board = 'nes/cartridge/board/nes-nrom.cpp'
        substitute(board, b'  return cpu.mdr();',
                   b'  if (addr >= 0x6000 && prgram.size) return prgram.read(addr & 8191);\n  return cpu.mdr();')
        substitute(board, b'void prg_write(unsigned addr, uint8 data) {',
                   b'''void prg_write(unsigned addr, uint8 data) {
  if (addr >= 0x6000 && addr < 0x8000 && prgram.size) prgram.write(addr & 8191, data);''')
    if name == 'clownmdemu':
        # Register the negotiated pixel format before the first palette
        # write. Otherwise early colors stay encoded in 0RGB1555 even
        # when the callback later sends the buffer as RGB565.
        marker = b'/* Initialise these to avoid a division by 0 in Geometry_Export. */'
        substitute('source/libretro-interface.c', marker,
                   b'clownmdemu_callbacks.colour_updated = fallback_colour_updated_callback;\r\n\t' + marker)
    if name in ('stella', 'stella2023'):
        # reset_system already publishes new AV information to a running
        # frontend. During initial load the first get_system_av_info owns it.
        port = 'src/os/libretro/libretro.cxx'
        substitute(port, b'static void update_variables(bool init = false)',
                   b'static void update_variables(bool init = false, bool publish = true)')
        substitute(port, b'if(geometry_update) update_geometry();',
                   b'if(geometry_update && publish) update_geometry();')
        substitute(port, b'  update_variables(false);', b'  update_variables(false, false);')
    if name == 'stella':
        # Without frontend VFS the port used to claim every optional
        # cartridge.pro was present, then fail when it tried to open it.
        node = 'src/os/libretro/FSNodeLIBRETRO.cxx'
        substitute(node, b'#include "FSNodeLIBRETRO.hxx"',
                   b'#include "FSNodeLIBRETRO.hxx"\n#include <sys/stat.h>')
        substitute(node, b'return true;  // VFS unavailable: assume exists (backward-compatible fallback)',
                   b'struct stat metadata{};\n  return isMemoryROM() || ::stat(_path.c_str(), &metadata) == 0;')
    if name == 'blastem':
        # Use BlastEm's existing resampler at the desktop output rate.
        # No change to master_clock, lines, or emulated device clocks.
        port = 'libblastem.c'
        file = directory / port
        file.write_bytes(blastem_options(file.read_bytes()))
        # The SMS mapper owns a stable 32 KiB cart RAM array, also used
        # on Game Gear. The frontend otherwise only sees Genesis SRAM.
        for view, value in ((b'sram_view', b'((sms_context *)current_system)->cart_ram'),
                            (b'sram_view_size', b'SMS_CART_RAM_SIZE')):
            keep = b'if (sram_view) {\n\t\t\treturn ' + view + b';\n\t\t}'
            substitute(port, keep, keep + b'\n\t\tif (current_system && '
                       b'(stype == SYSTEM_SMS || stype == SYSTEM_GAME_GEAR)) return ' + value + b';')
        # Match the Mega Drive layout used by the existing Sega players.
        # The Master System reads the B and C signal lines for 1 and 2.
        substitute(port, b'BUTTON_A, BUTTON_X, BUTTON_MODE, BUTTON_START, DPAD_UP, DPAD_DOWN,',
                   b'BUTTON_B, BUTTON_A, BUTTON_MODE, BUTTON_START, DPAD_UP, DPAD_DOWN,')
        substitute(port, b'DPAD_LEFT, DPAD_RIGHT, BUTTON_B, BUTTON_Y, BUTTON_Z, BUTTON_C',
                   b'DPAD_LEFT, DPAD_RIGHT, BUTTON_C, BUTTON_Y, BUTTON_X, BUTTON_Z')
        for key, before, after in (('B','A','B'), ('A','B','C'), ('Y','X','A'), ('L','Z','X'), ('R','C','Z')):
            line = f'RETRO_DEVICE_ID_JOYPAD_{key},     '
            substitute(port, f'{line}"{before}"'.encode(), f'{line}"{after}"'.encode())
        substitute(port, b'if (new_state != prev_state[port][id]) {', b'''if (new_state != prev_state[port][id]) {
                if (stype == SYSTEM_SMS && !port && id == RETRO_DEVICE_ID_JOYPAD_START) {
                    if (new_state) current_system->gamepad_down(current_system, GAMEPAD_MAIN_UNIT, MAIN_UNIT_PAUSE);
                    prev_state[port][id] = new_state;
                    continue;
                }''')
        # Game Gear uses the 262-line clock. The libretro port interprets
        # every standard other than VID_NTSC as PAL, displacing the LCD by
        # 25 rows and reporting a 50 Hz rate for a 60 Hz handheld.
        substitute(port, b'video_standard = std;',
                   b'video_standard = std == VID_GAMEGEAR ? VID_NTSC : std;')
        # Crop the handheld's hidden tile area within the normal framebuffer.
        substitute(port, b'if (width != last_width || height != last_height) {',
                   b'''unsigned left = overscan_left, top = overscan_top;
        if (stype == SYSTEM_GAME_GEAR && width >= 256 && height >= 192) {
            left += 48;
            top += (height - 144) / 2;
            width = 160;
            height = base_height = 144;
        }
        if (width != last_width || height != last_height) {''')
        substitute(port, b'.aspect_ratio = frame_aspect(width, base_height, h40)',
                   b'.aspect_ratio = stype == SYSTEM_GAME_GEAR ? 160.0f/144 : frame_aspect(width, base_height, h40)')
        substitute(port, b'fb + overscan_left + LINEBUF_SIZE * overscan_top',
                   b'fb + left + LINEBUF_SIZE * top')
        substitute(port, b'av_info.timing.sample_rate = master_clock / (7 * 6 * 24); //sample rate of YM2612',
                   b'av_info.timing.sample_rate = 48000;')
        substitute(port, b'const size_t *buffer = data;\n\tcurrent_system->deserialize(',
                   b'const size_t *buffer = data;\n\tif (!buffer || size < sizeof(*buffer) || !*buffer'
                   b' || *buffer > size - sizeof(*buffer)) return false;\n\tcurrent_system->deserialize(')
    if name in ('sameboy', 'sameduck'):
        # Use the core's native 48 kHz mixer directly. The upstream
        # desktop setting assumes an external 384 kHz low-pass resampler.
        substitute('libretro/libretro.c', b'#define AUDIO_FREQUENCY 384000',
                   b'#define AUDIO_FREQUENCY 48000')
        # Look up no tools through the host's /etc/alternatives.
        substitute('libretro/Makefile', b'MKDIR := $(shell which mkdir)', b'MKDIR := /usr/bin/mkdir')
    if name == 'sameduck':
        # One complete stereo callback per frame instead of ~48,000
        # individual trips through libffi per second. Keep a fixed cap
        # even if the emulator runs a long frame.
        port = 'libretro/libretro.c'
        sub_sample = b'static retro_audio_sample_t audio_sample_cb;'
        substitute(port, sub_sample, sub_sample + b'''
static retro_audio_sample_batch_t rv_batch;
static int16_t rv_pcm[1024 * 2];
static size_t rv_frames;
static void rv_flush(void) {
    if (rv_frames) rv_batch(rv_pcm, rv_frames);
    rv_frames = 0;
}''')
        substitute(port, b'audio_sample_cb(sample->left, sample->right);', b'''if (rv_batch) {
                rv_pcm[rv_frames * 2] = sample->left;
                rv_pcm[rv_frames * 2 + 1] = sample->right;
                if (++rv_frames == 1024) rv_flush();
            } else audio_sample_cb(sample->left, sample->right);''')
        batch = b'void retro_set_audio_sample_batch(retro_audio_sample_batch_t cb)\n{'
        substitute(port, batch, batch + b'\n    rv_batch = cb;')
        substitute(port, b'    initialized = true;\n}', b'    rv_flush();\n    initialized = true;\n}')
    if name == 'geargrafx':
        # 1176 is for LaserActive discs. The admitted HuCard profile
        # disables overscan, so even mixed-resolution lines fit in 1024.
        substitute('platforms/libretro/libretro.cpp', b'#define MAX_SCREEN_WIDTH 1176',
                   b'#define MAX_SCREEN_WIDTH 1024')
    if name == 'mednafen_pce':
        # Report the output ceiling for no-overscan HuCards. Leave the
        # internal 2048-pixel staging buffer and RGB565 stride intact.
        substitute('libretro.cpp', b'#define MEDNAFEN_CORE_GEOMETRY_MAX_W 2048',
                   b'#define MEDNAFEN_CORE_GEOMETRY_MAX_W 1024')
    if name == 'vbam':
        port = 'src/libretro/libretro.cpp'
        # Loading a Game Boy game sets the initial border size. Defer its
        # announcement to get_system_av_info, preserving runtime changes.
        substitute(port, b'static void SetGBBorder(unsigned val)',
                   b'static void SetGBBorder(unsigned val, bool publish = true)')
        substitute(port, b'    retro_get_system_av_info(&avinfo);',
                   b'    if (!publish) return;\n    retro_get_system_av_info(&avinfo);')
        substitute(port, b'static void update_variables(bool startup)',
                   b'static void update_variables(bool startup, bool publish = true)')
        substitute(port, b'SetGBBorder(gbBorderOn);', b'SetGBBorder(gbBorderOn, publish);')
        substitute(port, b'   update_variables(false);\n   uint8_t* state_buf',
                   b'   update_variables(false, false);\n   uint8_t* state_buf')
        for line in (br'log_cb(RETRO_LOG_INFO, "Controller %d device: %d\n", port + 1, device);',
                     br'log_cb(RETRO_LOG_INFO, "SET_SUPPORT_INPUT_BITMASK: yes\n");'):
            substitute(port, line, b'if (log_cb) ' + line)
    if name in ('mesen', 'mesen-s'):
        # Keep the initial size in get_system_av_info. As with the other
        # fixed-size ports, publish viewport changes only from retro_run.
        port = 'Libretro/libretro.cpp'
        substitute(port, b'void update_settings()', b'void update_settings(bool in_frame = false)')
        substitute(port, b'\n\t\t\tupdate_settings();', b'\n\t\t\tupdate_settings(true);')
        site = b'\n\t\t' + (b'env_cb' if name == 'mesen' else b'retroEnv') + b'(RETRO_ENVIRONMENT_SET_GEOMETRY, &avInfo);'
        substitute(port, site, b'\n\t\tif(in_frame) ' + site.lstrip())
        # The frontend registers callbacks before retro_init. Upstream
        # forwards directly to objects created inside retro_init. Retain
        # those pointers until all four objects exist. Keep re-registration
        # after init working and clear the pointers on deinit.
        anchor = b'static retro_log_printf_t logCallback = nullptr;'
        fields, attach, clear = [anchor], [], []
        renderer, sound = ((b'_console->GetVideoRenderer()', b'_console->GetSoundMixer()')
                           if name == 'mesen' else (b'_renderer', b'_soundManager'))
        for kind, target, method, argument in (
            (b'video_refresh', renderer, b'SetVideoCallback', b'sendFrame'),
            (b'audio_sample_batch', sound, b'SetSendAudioSample', b'audioSampleBatch'),
            (b'input_poll', b'_keyManager', b'SetPollInput', b'pollInput'),
            (b'input_state', b'_keyManager', b'SetGetInputState', b'getInputState'),
        ):
            field = b'pending_' + kind
            fields.append(b'static retro_' + kind + b'_t ' + field + b' = nullptr;')
            call = target + b'->' + method + b'(' + argument + b');'
            substitute(port, call, field + b' = ' + argument + b';\n\t\tif(_keyManager) ' + call)
            attach.append(b'if(' + field + b') ' + call.replace(argument, field))
            clear.append(field + b' = nullptr;')
        substitute(port, anchor, b'\n'.join(fields))
        init = b'_keyManager.reset(new LibretroKeyManager(_console));'
        substitute(port, init, b'\n\t\t'.join([init, *attach]))
        substitute(port, b'_keyManager.reset();', b'\n\t\t'.join([b'_keyManager.reset();', *clear]))
    if name in ('nestopia', 'quicknes'):
        # These two ports publish an intermediate viewport inside load_game.
        # The frontend reads the final AV struct immediately after loading.
        # Reserve SET_GEOMETRY for in-frame changes, as required by the
        # worker. Never omit an in-frame notification or an audio change.
        port = 'libretro/libretro.cpp'
        substitute(port, b'static void check_variables(void)',
                   b'static void check_variables(bool in_frame = false)')
        substitute(port, b'\n      check_variables();', b'\n      check_variables(true);')
        call = b'environ_cb(RETRO_ENVIRONMENT_SET_GEOMETRY, '
        substitute(port, call, b'if (in_frame) ' + call)
    if name == 'quicknes':
        # The NROM mapper leaves $6000 unmapped even when the header
        # declares battery RAM. Reconnect the existing SRAM buffer on
        # reset and state load only for battery-backed NROM.
        substitute('nes_emu/mappers/mapper000.hpp',
                   b'virtual void apply_mapping() { }',
                   b'virtual void apply_mapping() { if (cart().has_battery_ram()) enable_sram(); }')
    if name == 'smsplus':
        # This core accepts a frontend with no log hook, then calls the
        # NULL function on every cartridge load. Preserve error returns.
        port = 'source/ports/libretro/smsplus_libretro.c'
        for line in (br'log_cb(RETRO_LOG_INFO, "CRC : 0x%08X\n", cart.crc);',
                     br'log_cb(RETRO_LOG_ERROR, "Cannot load required colero rom: %s\n", bios_path);'):
            substitute(port, line, b'if (log_cb) '+line)
        # The two BIOS calls share their format string. Neither is
        # required on the reviewed cartridge routes.
        call = br'log_cb(RETRO_LOG_INFO, "bios loaded:      %s\n", bios_path);'
        data = (directory/port).read_bytes()
        require(data.count(call) == 2, 'Unexpected BIOS log sites')
        substitute(port, data, data.replace(call, b'if (log_cb) '+call))
        # Avoid ambiguous short banks. The optional 512-byte copier header
        # is removed by the upstream loader before the ROM is mapped.
        load = b'load_rom_mem((const char*)info->data, info->size);'
        substitute(port, load,
                   b'if (!info->data || info->size < 0x4000 || info->size > 0x400200 ||\n'
                   b'       (info->size % 0x4000 != 0 && info->size % 0x4000 != 512)) return false;\n'
                   b'   if (!'+load[:-1]+b') return false;')
        substitute('source/loadrom.c', b'cart.rom = malloc(cart.size);\t\r\n\r\n\t/* Take care',
                   b'cart.rom = malloc(cart.size);\r\n\tif (!cart.rom) return 0;\r\n\r\n\t/* Take care')

    if name == 'virtualjaguar':
        # No original console or CD firmware in this build. The core's
        # open ROM supplies the boot image. Permit only direct-entry
        # cartridge programs which do not require a real boot ROM.
        for symbol, file, size in (
            ('jaguarBootROM', 'jagbios', 0x20000), ('jaguarBootROM_M', 'jagbios_m', 0x20000),
            ('jaguarCDBootROM', 'jagcdbios', 0x40000), ('jaguarDevCDBootROM', 'jagdevcdbios', 0x40000),
        ):
            bios = f'src/bios/{file}.c'
            old = (directory/bios).read_bytes()
            require(f'uint8_t {symbol}[{size:#x}] = '.encode() in old, 'Unexpected firmware object')
            substitute(bios, old, f'#include "{file}.h"\nuint8_t {symbol}[{size:#x}] = {{0}};\n'.encode())
        substitute('scripts/gen-version-h.sh', b'GIT_REV=$("$ROOT/scripts/build-id.sh")',
                   b'GIT_REV='+commit[:10].encode())
        load = b'bool retro_load_game(const struct retro_game_info *info)\n{'
        substitute('libretro.c', load, load+b'\n'
                   b'   if (!info || !info->data || info->size > 0x600000 || info->size < 0x20000 ||\n'
                   b'       JaguarCartNeedsBIOS((const uint8_t *)info->data, (uint32_t)info->size)) return false;')
        substitute('libretro.c', b'   stage_cart_boot_rom();',
                   b'   if (jaguar_cd_mode || vjs.biosType != BT_OPEN || vjs.useJaguarBIOS) return false;\n'
                   b'   stage_cart_boot_rom();')
        # Preserve the emulated EEPROM's erased contents on first use.
        # Otherwise the first frame unpacks an uninitialized (zeroed)
        # frontend buffer. Explicit saves still overwrite it before play.
        substitute('libretro.c', b'   save_data_needs_unpack = true;',
                   b'   eeprom_pack_save_buf();\n   save_data_needs_unpack = true;')
    if name == 'cap32':
        # The direct profile accepts only CPC Plus cartridges. Propagate
        # read failures instead of silently starting an empty computer.
        adapter = 'libretro/libretro-core.c'
        substitute(adapter, b'if (game) {\r\n      strcpy(retro_content_filepath,',
                   b'if (!game || !game->path || strlen(game->path) >= sizeof(retro_content_filepath)'
                   b' || strlen(game->path) >= sizeof(cart_name)) return false;\n'
                   b'   if (game) {\n      strcpy(retro_content_filepath,')
        substitute(adapter, b'   computer_load_bios();',
                   b'   if (!file_check_extension(retro_content_filepath, sizeof(retro_content_filepath),'
                   b' EXT_FILE_CPR, 3) || cart_start(retro_content_filepath) != 0) return false;')
        substitute('cap32/cart.c', b'if(!fread(pBuffer, sizeof(uint8_t), CPR_FILE_MAX_SIZE, pfile))',
                   b'size_t got = fread(pBuffer, sizeof(uint8_t), CPR_FILE_MAX_SIZE, pfile);\n'
                   b'   if(got < 12 || extractChunkSize(pBuffer) != got - 8)')
    if name == 'atari800':
        # The Libretro logging interface is optional. Keep warnings and
        # errors, avoid the core's informational diagnostics on stderr.
        adapter = 'libretro/libretro-core.c'
        substitute('libretro/config.h', b'#define HAVE_SYSTEM 1', b'#undef HAVE_SYSTEM')
        # Respect the stock XL's single POKEY. The adapter's existing
        # mono branch duplicates its signal to both frontend channels.
        substitute('libretro/platform.c', b'setup->channels=2;',
                   b'if (setup->channels != 1 && setup->channels != 2) return FALSE;')
        substitute(adapter, b'    (void)level;\r\n\r\n    va_start(va, fmt);',
                   b'    if (level < RETRO_LOG_WARN) return;\r\n    va_start(va, fmt);')
        substitute(adapter, b'fprintf(stderr, "[libretro-atari800]: Got size:',
                   b'log_cb(RETRO_LOG_INFO, "[libretro-atari800]: Got size:')
        substitute(adapter, b'printf(" port(%d)=%d \\n", port, device);',
                   b'log_cb(RETRO_LOG_INFO, " port(%d)=%d \\n", port, device);')
        # Settle the initial PAL -> NTSC switch *before* the frontend
        # queries timing. Leave dynamic transitions visible to the
        # worker so it can reject them during a session.
        substitute(adapter, b'    libretro_emu_init_run();\r\n\r\n    UpdateExternalPalette();',
                   b'    libretro_emu_init_run();\n'
                   b'    update_variables();\n'
                   b'    if (ToggleTV) {\n'
                   b'        Atari800_SetTVMode(CURRENT_TV);\n'
                   b'        if (Atari800_tv_mode != CURRENT_TV) return false;\n'
                   b'        ToggleTV = 0;\n'
                   b'    }\n'
                   b'    UpdateExternalPalette();')
    if name == 'pokemini':
        # Keep this core entirely buffer-based. The worker owns the 8 KiB
        # EEPROM and the core always uses its embedded open firmware.
        adapter = 'libretro/libretro.c'
        data = (directory/adapter).read_bytes()
        start = data.index(b'// Set file paths')
        substitute(adapter, data[start:data.index(b'\n}', start)],
                   b'CommandLine.eeprom_file[0] = CommandLine.bios_file[0] = 0;')
        substitute(adapter, b'CommandLine.forcefreebios = 0; // OFF', b'CommandLine.forcefreebios = 1;')
        substitute(adapter, b'\tchar slash;\n', b'')
        substitute(adapter, b'if (!passed)\n\t\tabort();', b'if (!passed)\n\t\treturn false;')
        substitute(adapter, b'\t\tabort();\n\t\n\t// Load EEPROM',
                   b'\t\treturn false;\n\n\t// Load EEPROM')
        start = data.index(b'if (FileExist(CommandLine.eeprom_file))')
        substitute(adapter, data[start:data.index(b'// Soft reset', start)],
                   b'rv_finalized = false;\n\trv_sync = true;\n\t')
        # The frontend restores a previous EEPROM after retro_load_game.
        # Refresh just the clock fields before the first instruction.
        substitute(adapter, b'void retro_run (void)\n{',
                   b'void retro_run (void)\n{\n'
                   b'    if (rv_sync) { PokeMini_SyncHostTime(); rv_sync = false; }')
        # Some titles save only on virtual power-off. The terminal
        # subregion is read exactly once. Only publish a halted EEPROM.
        substitute(adapter, b'void *retro_get_memory_data(unsigned type)\n{', b'''#define RV_END_EEPROM (0x5000u | RETRO_MEMORY_SAVE_RAM)
static bool rv_finalized, rv_sync;
static void SimulatePowerOff(void);
void *retro_get_memory_data(unsigned type)
{
    if (type == RV_END_EEPROM) {
        if (rv_finalized) return NULL;
        rv_finalized = true;
        SimulatePowerOff();
        return MinxCPU.Status == MINX_STATUS_HALT ? EEPROM : NULL;
    }
    if (type == RETRO_MEMORY_SAVE_RAM) return EEPROM;''')
        substitute(adapter, b'size_t retro_get_memory_size(unsigned type)\n{',
                   b'size_t retro_get_memory_size(unsigned type)\n{\n'
                   b'    if (type == RETRO_MEMORY_SAVE_RAM || type == RV_END_EEPROM) return 8192;')
        start = data.index(b'// Power off console')
        substitute(adapter, data[start:data.index(b'// Terminate emulator', start)],
                   b'if (!rv_finalized) SimulatePowerOff();\n\n\t')
    if name == 'uzem':
        adapter = 'uzem_libretro.cpp'
        # Uzem emits an individual PWM sample on each scanline. Keep that
        # fast path in the core and send a single bounded batch each frame.
        substitute('audio_driver_libretro.cpp', b'extern retro_audio_sample_t audio_cb;',
                   b'extern void rv_sample(int16_t sample);')
        substitute('audio_driver_libretro.cpp', b'audio_cb(sample, sample);', b'rv_sample(sample);')
        substitute(adapter, b'void retro_run(void)', b'''static int16_t rv_pcm[4096];
static unsigned rv_count;

void rv_sample(int16_t sample)
{
   if (rv_count < 2048)
      rv_pcm[2 * rv_count] = rv_pcm[2 * rv_count + 1] = sample;
   if (rv_count <= 2048) rv_count++;
}

void retro_run(void)''')
        substitute(adapter, b'while (uzebox.scanline_count == -999)\r\n\t\tuzebox.exec();\r\n'
                   b'\twhile (uzebox.scanline_count != -999)\r\n\t\tuzebox.exec();',
                   b'''unsigned budget = 4000000;
   rv_count = 0;
   for (int phase = 0; phase < 2; phase++) {
      while ((uzebox.scanline_count == -999) == (phase == 0)) {
         if (!budget-- || rv_count > 2048) return;
         uzebox.exec();
      }
   }
   if (rv_count > 2048) return;
   if (rv_count) audio_batch_cb(rv_pcm, rv_count);''')
        substitute(adapter, b'framebuffer = (uint32_t *)malloc(sizeof(uint32_t) * 720 * 224);',
                   b'framebuffer = (uint32_t *)calloc(720 * 224, sizeof(uint32_t));\n'
                   b'    if (!framebuffer) return false;\n'
                   b'    memset(uzebox.eeprom, 0xff, sizeof(uzebox.eeprom));')
        substitute(adapter, b'info->geometry.base_height = half_width ? 224U : 448U;',
                   b'info->geometry.base_height = 224U;')
        # The upstream state omits timer phase. Save values only. Never
        # serialize the emulator object with its host pointers and drivers.
        fields = ('cycleCounter elapsedCycles prevCyclesCounter elapsedCyclesSleep lastCyclesSleep '
                  'prevPortB prevWDR watchdogTimer cycle_ctr_ins T16_latch TCNT1 timer1_next '
                  'timer1_base itd_TIFR1 dly_out dly_TCCR1B dly_TCNT1L dly_TCNT1H '
                  'pixel_raw new_input_mode latched_buttons[0] latched_buttons[1]').split()
        hook = '\npublic:\n    void rv_clock(unsigned *p, bool restore) {\n'
        for index, field in enumerate(fields):
            hook += f'        if (restore) {field} = p[{index}]; else p[{index}] = {field};\n'
        hook += '    }\nprivate:\n'
        substitute('avr8.h', b'unsigned int cycleCounter;', hook.encode()+b'    unsigned int cycleCounter;')
        substitute(adapter, b'unsigned cycleCounter, elapsedCycles,prevCyclesCounter,elapsedCyclesSleep,lastCyclesSleep;\r\n'
                   b'\tunsigned prevPortB, prevWDR, watchdogTimer;', f'unsigned timing[{len(fields)}];'.encode())
        substitute(adapter, b'cpu_state_buf.pc = uzebox.pc;',
                   b'uzebox.rv_clock(cpu_state_buf.timing, false);\n    cpu_state_buf.pc = uzebox.pc;')
        substitute(adapter, b'uzebox.pc = cpu_state_buf.pc;',
                   b'uzebox.rv_clock(cpu_state_buf.timing, true);\n        uzebox.pc = cpu_state_buf.pc;')

    if name == 'race':
        # Never open an .ngf file in the core. Keep the delta to the
        # exact admitted cartridge alongside its volatile state. At the
        # normal SRAM boundary the worker owns the separate delta buffer.
        source = (directory/'flash.c').read_bytes()
        methods = source[source.index(b'void writeSaveGameFile(void)'):
                         source.index(b'void flashWriteByte(')]
        substitute('flash.c', methods, b'''void writeSaveGameFile(void) { needToWriteFile = 0; }
void loadSaveGameFile(void) { }

''')
        adapter = 'libretro/libretro.c'
        substitute(adapter, b'void retro_run(void)\n{', b'''static unsigned char rv_base[MAINROM_SIZE_MAX];
static unsigned char rv_delta[MAINROM_SIZE_MAX];
static size_t rv_length;
static bool rv_started;
static void rv_snapshot(void)
{
   for (size_t i = 0; i < rv_length; ++i) rv_delta[i] = mainrom[i] - rv_base[i];
}
static void rv_apply(void)
{
   for (size_t i = 0; i < rv_length; ++i) mainrom[i] = rv_base[i] + rv_delta[i];
   rv_started = true;
}

void retro_run(void)
{
   if (!rv_started) rv_apply();''')
        sound = b'   system_sound_chipreset(RETRO_SAMPLE_RATE);\n\n   {'
        substitute(adapter, sound,
                   b'''   if (m_emuInfo.romSize <= 0 || m_emuInfo.romSize > MAINROM_SIZE_MAX)
      return false;
   rv_length = (size_t)m_emuInfo.romSize;
   memcpy(rv_base, mainrom, rv_length);
   memset(rv_delta, 0, rv_length);
   rv_started = false;
   system_sound_chipreset(RETRO_SAMPLE_RATE);

   {''')
        substitute(adapter, b'return state_get_size();', b'return state_get_size() + rv_length;')
        substitute(adapter, b'''   if (size < state_get_size())
      return false;
   return state_store_mem(data);''', b'''   if (!data || size != retro_serialize_size() || !state_store_mem(data))
      return false;
   if (rv_started) rv_snapshot();
   memcpy((unsigned char *)data + state_get_size(), rv_delta, rv_length);
   return true;''')
        substitute(adapter, b'''   int ret;
   if (size < state_get_size())
      return false;
   ret = state_restore_mem((void*)data);
   return (ret == 1);''', b'''   if (!data || size != retro_serialize_size() || state_restore_mem((void*)data) != 1)
      return false;
   memcpy(rv_delta, (const unsigned char *)data + state_get_size(), rv_length);
   rv_apply();
   return true;''')
        substitute(adapter, b'void *retro_get_memory_data(unsigned type)\n{', b'''void *retro_get_memory_data(unsigned type)
{
   if (type == RETRO_MEMORY_SAVE_RAM && rv_length)
   {
      if (rv_started) rv_snapshot();
      return rv_delta;
   }''')
        substitute(adapter, b'size_t retro_get_memory_size(unsigned type)\n{',
                   b'size_t retro_get_memory_size(unsigned type)\n{\n'
                   b'   if (type == RETRO_MEMORY_SAVE_RAM) return rv_length;')
    if name == 'mednafen_ngp':
        # The full cartridge is writable flash. Keep a fixed-size per-byte
        # difference relative to the exact admitted ROM in the worker. No
        # native paths, variable block lists or serialized copies of the ROM.
        base = 'mednafen/ngp/'
        substitute(base+'rom.c', b'flash_read();', b'/* Managed after the initial reset. */')
        substitute(base+'rom.c', b'flash_commit();', b'/* Acquired before unload. */')
        flash = (directory/base/'flash.c').read_bytes()
        begin = flash.index(b'void flash_write(')
        end = flash.index(b'uint8_t *make_flash_commit(', begin)
        substitute(base+'flash.c', flash[begin:end], b'''void flash_write(uint32_t address, uint16_t size)
{
   /* The emulated write still updates ngpc_rom.data. No file block table. */
   memory_flash_command = false;
}

''')
        adapter = 'libretro.c'
        substitute(adapter, b'info->need_fullpath    = true;', b'info->need_fullpath    = false;')
        substitute(adapter, b'void StateAction(StateMem *sm, int load, int data_only)\n{',
                   b'''static uint8_t rv_flash[4 * 1024 * 1024];
static bool rv_started, rv_state_ok;

static void rv_snapshot(void)
{
   size_t i;
   for (i = 0; i < ngpc_rom.length; i++)
      rv_flash[i] = ngpc_rom.data[i] - ngpc_rom.orig_data[i];
}

static void rv_restore(void)
{
   size_t i;
   for (i = 0; i < ngpc_rom.length; i++)
      ngpc_rom.data[i] = ngpc_rom.orig_data[i] + rv_flash[i];
}

void StateAction(StateMem *sm, int load, int data_only)
{
   SFORMAT rv[] = {
      { rv_flash, ngpc_rom.length, 0, "RV_delta" }, SFEND
   };''')
        substitute(adapter, b'FLASH_StateAction(sm, load, data_only);', b'''if (!load && rv_started)
      rv_snapshot();
   rv_state_ok = MDFNSS_StateAction(sm, load, data_only, rv, "RVFLASH", false);
   if (load && rv_state_ok)
      rv_restore();''')
        substitute(adapter, b'if (!info)\n      return false;',
                   b'if (!info || !info->data || info->size < 64 || info->size > sizeof(rv_flash))\n'
                   b'      return false;')
        substitute(adapter, b'ngpgfx_set_pixel_format(NGPGfx, RETRO_PIX_DEPTH);',
                   b'rv_started = false;\n   rv_snapshot();\n   ngpgfx_set_pixel_format(NGPGfx, RETRO_PIX_DEPTH);')
        substitute(adapter, b'void retro_run(void)\n{', b'''void retro_run(void)
{
   if (!rv_started)
   {
      rv_restore();
      rv_started = true;
   }''')
        substitute(adapter, b'   memcpy(data, st.data, size);',
                   b'   ret = ret && rv_state_ok && st.len == size;\n   if (ret) memcpy(data, st.data, size);')
        substitute(adapter, b'   MDFNSS_LoadSM(&st, 0, 0);\n\n   return true;',
                   b'   rv_state_ok = false;\n   MDFNSS_LoadSM(&st, 0, 0);\n   return rv_state_ok;')
        substitute(adapter, b'void *retro_get_memory_data(unsigned type)\n{', b'''void *retro_get_memory_data(unsigned type)
{
   if (type == RETRO_MEMORY_SAVE_RAM && ngpc_rom.data)
   {
      if (rv_started) rv_snapshot();
      return rv_flash;
   }''')
        substitute(adapter, b'size_t retro_get_memory_size(unsigned type)\n{',
                   b'size_t retro_get_memory_size(unsigned type)\n{\n'
                   b'   if (type == RETRO_MEMORY_SAVE_RAM) return ngpc_rom.length;')

    if name in ('arduous', 'wasm4'):
        # Source archives have no Git metadata. Use the actual revision.
        src = 'runtimes/native/' if name == 'wasm4' else ''
        substitute(src+'CMakeLists.txt', b'set(GIT_VERSION "unknown")',
                   b'set(GIT_VERSION "'+commit[:10].encode()+b'")')
    if name == 'handy':
        # Offer only the cartridge's actual EEPROM, via the managed SRAM
        # interface. No save-directory lookup, native file load or file write.
        substitute('lynx/eeprom.h',
                   b'bool Available(void){ return ((type != 0) && !string_is_empty(filename)); };',
                   b'bool Available(void){ return (type & 7) >= 1 && (type & 7) <= 5; }\n'
                   b'   void *SaveData() { return Available() ? romdata : NULL; }\n'
                   b'   int SaveBytes() { return Available() ? Size() : 0; }')
        substitute('lynx/system.cpp', b'mEEPROM->Load();', b'/* Restored through Libretro after load. */')
        substitute('lynx/system.cpp', b'if(mEEPROM!=NULL) mEEPROM->Save();',
                   b'/* Published through Libretro before unload. */')
        adapter = 'libretro/libretro.cpp'
        # The locked worker can decline logging. Never use an uninitialized
        # callback in that case. Supply the same admitted bytes on both paths.
        substitute(adapter, b'struct retro_log_callback log;', b'struct retro_log_callback log = {};')
        substitute(adapter, b'environ_cb(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, &log);\n'
                   b'   if (log.log)\n      log_cb = log.log;',
                   b'log_cb = environ_cb(RETRO_ENVIRONMENT_GET_LOG_INTERFACE, &log) ? log.log : NULL;')
        substitute(adapter, b'vsprintf(msg, format, ap);', b'vsnprintf(msg, sizeof(msg), format, ap);')
        substitute(adapter, b'content_path = info->path;\n      content_data = NULL;\n      content_size = 0;',
                   b'if (!info->data || !info->size) return false;\n'
                   b'      content_data = (const UBYTE *)info->data;\n      content_size = info->size;')
        substitute(adapter, b'content_file = path_basename(content_path);',
                   b'content_file = path_basename(info->path);')
        substitute(adapter, b'environ_cb(RETRO_ENVIRONMENT_GET_SAVE_DIRECTORY, &eeprom_dir);',
                   b'eeprom_dir = NULL;')
        substitute(adapter, b'if (lynx && type == RETRO_MEMORY_SYSTEM_RAM)',
                   b'if (lynx && type == RETRO_MEMORY_SAVE_RAM) return lynx->mEEPROM->SaveData();\n'
                   b'   if (lynx && type == RETRO_MEMORY_SYSTEM_RAM)')
        substitute(adapter, b'if (type == RETRO_MEMORY_SYSTEM_RAM)',
                   b'if (lynx && type == RETRO_MEMORY_SAVE_RAM) return lynx->mEEPROM->SaveBytes();\n'
                   b'   if (type == RETRO_MEMORY_SYSTEM_RAM)')
    if name == 'arduous':
        # This upstream core has no settings. Publish the empty list so
        # the same exact registration check applies to every worker.
        substitute('src/libretro/libretro.cpp', b'    bool no_rom = false;',
                   b'    static const struct retro_variable empty[] = {{nullptr, nullptr}};\n'
                   b'    cb(RETRO_ENVIRONMENT_SET_VARIABLES, (void *)empty);\n'
                   b'    bool no_rom = false;')
        # The upstream wrapper passes a sample count to memcpy (which
        # expects bytes), leaving the second half of every batch silent.
        substitute('src/libretro/libretro.cpp',
                   b'memcpy(audio_buffer, arduous->getAudioBuffer().data(), TIMING_SAMPLE_RATE / TIMING_FPS * 2);',
                   b'const auto samples = arduous->getAudioBuffer();\n'
                   b'    if (samples.size() != sizeof(audio_buffer) / sizeof(audio_buffer[0])) return;\n'
                   b'    memcpy(audio_buffer, samples.data(), sizeof(audio_buffer));')
    if name == 'jaxe':
        # Keep the fractional phase. Integer division of 1,000,000 by
        # 44,100 truncated the sample period to 22 us (45,454 Hz).
        for step in (b'cycle_step', b'cycle_audio_step'):
            line = b'audio_counter_resample += ' + step
            substitute('src/libretro.c', line+b';', line+b' * AUDIO_RESAMPLE_RATE;')
        for op in (b'>=', b'-='):
            prefix = b'audio_counter_resample ' + op + b' ONE_SEC'
            substitute('src/libretro.c', prefix+b' / AUDIO_RESAMPLE_RATE', prefix)
    return changes


def inspect(path, receipt):
    result = subprocess.check_output(['/usr/bin/readelf', '-Whlds', path], env={'LANG': 'C'}, timeout=10)
    receipt.write_bytes(result)
    info = result.decode('utf-8', 'replace')
    deps = sorted(re.findall(r'\(NEEDED\).*?\[(.*?)\]', info))
    symbols = set(re.findall(r'FUNC\s+GLOBAL\s+DEFAULT\s+\d+\s+retro_(\w+)', info))
    require(EXPORTS <= symbols, f'Missing ABI exports {EXPORTS - symbols}')
    allowed = {'libc.so.6', 'libm.so.6', 'libstdc++.so.6', 'libgcc_s.so.1'}
    if path.name in ('mednafen_supafaust_libretro.so', 'mesen_libretro.so', 'dosbox_libretro.so',
                     'mesen-s_libretro.so', 'mesen2_libretro.so', 'stella_libretro.so', 'stella2023_libretro.so',
                     'jgenesis_libretro.so', 'irogb_libretro.so', 'rustynes_libretro.so',
                     'boytacean_libretro.so', 'holani_libretro.so'):
        # These cores use POSIX thread-local storage. Verify the loader
        # dependency and TLS reference explicitly on this architecture.
        if path.name in ('stella_libretro.so', 'stella2023_libretro.so'):
            allowed = {'libc.so.6', 'libm.so.6'}
        if path.name in ('jgenesis_libretro.so', 'rustynes_libretro.so',
                         'boytacean_libretro.so', 'holani_libretro.so'):
            allowed = {'libc.so.6', 'libm.so.6', 'libgcc_s.so.1'}
            if path.name in ('holani_libretro.so', 'rustynes_libretro.so'):
                allowed.remove('libm.so.6')
            require(not re.search(r'\bUND\s+(?:popen|socket|connect|system|fork|exec\w*)(?:@|\s)', info),
                    'Unexpected host interaction in Rust adapter')
        if path.name == 'irogb_libretro.so':
            allowed = {'libc.so.6', 'libgcc_s.so.1', 'libstdc++.so.6'}
        allowed.add('ld-linux-x86-64.so.2')
        require(set(deps) == allowed and 'UND __tls_get_addr@GLIBC_2.3 ' in info, 'Unexpected TLS linkage')
    require(set(deps) <= allowed, f'Unexpected dependencies {deps}')
    require(all(token in info for token in ('ELF64', 'X86-64', 'DYN (Shared object file)',
                                            'GNU_RELRO', 'BIND_NOW', 'GNU_STACK')), 'Wrong ELF type or hardening')
    # Check every program header and dynamic tag before the symbol tables.
    # A local variable called RPATH (Atari800's cartridge path) is not
    # a dynamic linker search path.
    mappings = info.partition('Symbol table ')[0]
    require('Program Headers:' in mappings and 'Dynamic section at offset' in mappings
            and not re.search(r'RWE|TEXTREL|RUNPATH|RPATH|INTERP', mappings),
            'Unexpected mapping or linkage')
    if path.name == 'dosbox_libretro.so':
        require(not re.search(r'\bUND\s+(?:iopl|sete?[ug]id|dlopen|dlsym|listen|bind|accept|send)(?:@|\s)',
                              info),
                'Unexpected passthrough or external library access')
    if path.name in ('atari800_libretro.so', 'desmume_libretro.so', 'desmume2015_libretro.so', 'dosbox_libretro.so'):
        require(not re.search(r'\bUND\s+(?:system|popen|fork|exec\w*|socket|connect)(?:@|\s)', info),
                'Unexpected host interaction')
    return deps


def dependency_key(name, upstream, commit):
    if name == 'emux_gb':
        return 'SameBoy'
    if name == 'fmsx':
        return 'blueMSX-libretro'
    if name in ('desmume', 'desmume2015'):
        return 'melonDS'
    if name in ('theodore', 'fake08', 'uw8', 'puzzlescript', 'hatarib', 'dosbox'):
        return upstream.replace('/', '--') + '@' + commit[:10]
    if name in ('ardens', 'hatari2014', 'hatari'):
        return upstream.replace('/', '--')
    if name == 'clownmdemu':
        key = upstream.replace('/', '--')
        if upstream not in ('libretro/libretro-common', 'Clownacy/clownmdemu-frontend-common',
                            'Clownacy/clownmdemu', 'Clownacy/clowncd'):
            key += '@' + commit[:10]
        return key
    return ('pico-' if name == 'picodrive' else 'd1-') + upstream.split('/')[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=SOURCES)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    name, root = args.name, args.output.absolute()
    require(os.getuid() == os.geteuid() != 0, 'Ordinary user required')
    os.umask(0o077)
    root.mkdir()
    repo, commit, pin = SOURCES[name]
    archive = args.source / repo / 'tree.tar'
    filename = f'{name}_libretro.so'
    recipe = commands(name, commit)
    origin = repo.partition('@')[0].replace('--', '/') if '--' in repo else 'libretro/' + repo
    lock = dict(repo=origin, source_commit=commit, archive_sha256=pin,
                recipe=recipe, env=ENV, driver=digest(Path(__file__)),
                toolchain={t: digest(Path('/usr/bin', t)) for t in
                           ('bwrap', 'gcc', 'g++', 'make', 'as', 'ld', 'readelf', 'cmake')})
    extra = GITLINKS.get(name, {})
    if extra:
        lock['gitlinks'] = extra
    manifest = root/'inputs.json'
    manifest.write_text(json.dumps(lock, sort_keys=True, indent=2)+'\n')
    builds = []
    for label in ('a', 'b'):
        directory = root / label
        require(digest(archive) == pin, 'Source pin mismatch')
        with tarfile.open(archive, 'r:') as handle:
            members = [m for m in handle if (m.isfile() or m.isdir()) and not m.name.startswith('.git')]
            handle.extractall(directory, members=members, filter='data')
        for folder, (upstream, revision, sha, files) in extra.items():
            source = args.source / dependency_key(name, upstream, revision) / 'tree.tar'
            require(digest(source) == sha, 'Gitlink pin mismatch ' + upstream)
            with tarfile.open(source, 'r:') as handle:
                items = []
                for path in files:
                    if path == '.':
                        items.extend(m for m in handle if m.isfile() and not m.name.startswith('.git'))
                    elif path.endswith('/'):
                        inputs = [m for m in handle if m.isfile() and m.name.startswith(path)]
                        require(inputs, 'Missing gitlink directory')
                        items.extend(inputs)
                    else:
                        items.append(handle.getmember(path))
                require(all(m.isfile() for m in items), 'Expected regular gitlink inputs')
                handle.extractall(directory/folder, members=items, filter='data')
            require(digest(source) == sha, 'Gitlink changed ' + upstream)
        if name in ('jgenesis', 'holani', 'boytacean', 'rustynes'):
            import runpy
            rust = Path(__file__).with_name('rust_build.py')
            support = runpy.run_path(str(rust))
            if name == 'jgenesis':
                overlay = support['prepare_jgenesis'](args.source, directory)
            else:
                overlay = support['prepare_libretro'](args.source, directory, name)
                overlay['recipe'] = digest(rust)
        else:
            overlay = prepare_sources(name, directory, commit)
        if overlay:
            changes = root/'overlay.json'
            if label == 'a':
                changes.write_text(json.dumps(overlay, sort_keys=True, indent=2)+'\n')
            require(json.loads(changes.read_text()) == overlay, 'Overlay mismatch')
        with (root / (label+'.log')).open('xb') as log:
            for command in recipe:
                isolated(directory, command, log)
                if name in ('holani', 'boytacean', 'rustynes') and 'tree' in command:
                    resolved = support['check_lock'](directory/'Cargo.lock', overlay)
                    if label == 'a':
                        (root/'lock.sha256').write_text(resolved+'\n')
                    require((root/'lock.sha256').read_text() == resolved+'\n', 'Resolution changed')
        output = ('build' if name in ('mgba', 'arduous', 'ardens', 'wasm4')
                  else 'rv-output' if name == 'lutro'
                  else 'bsnes/out' if name == 'bsnes_hd_beta' else '')
        core = directory / output / filename
        require(core.resolve() == core and stat.S_ISREG(core.lstat().st_mode)
                and core.stat().st_nlink == 1 and 0 < core.stat().st_size < 32 * 1024**2, 'Output differs')
        deps = inspect(core, root/(label+'.elf'))
        builds.append(core)
    require(digest(archive) == pin and builds[0].read_bytes() == builds[1].read_bytes(),
            'Input or output mismatch')
    record = dict(name=name, filename=filename, source_commit=commit, size=builds[0].stat().st_size,
                  sha256=digest(builds[0]), manifest_sha256=digest(manifest), dependencies=deps,
                  builds=['a', 'b'], byte_identical=True)
    (root/'result.json').write_text(json.dumps(record,sort_keys=True,indent=2)+'\n')
    print(json.dumps(record,sort_keys=True))


if __name__ == '__main__':
    main()
