"""
whatsapp_script/wa_errors.py
============================
Erreurs de publication, rangées par portée (spec §5.7) :
- PostFailed : UNE offre (retentée au passage suivant) ; la chaîne continue ;
- ChannelUnavailable : UNE chaîne (introuvable, compte pas administrateur) ; les autres continuent ;
- ProfileStop : tout le PROFIL (session perdue, profil occupé, Chrome figé) ; les autres profils continuent ;
- AccountRestricted : ProfileStop + pause de 24 h du profil (message de restriction de WhatsApp).
"""

from __future__ import annotations


class PostFailed(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}{f' : {detail}' if detail else ''}")
        self.reason = reason


class ChannelUnavailable(Exception):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}{f' : {detail}' if detail else ''}")
        self.reason = reason


class ProfileStop(Exception):
    pass


class AccountRestricted(ProfileStop):
    pass
