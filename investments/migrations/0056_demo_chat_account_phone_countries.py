import secrets

from django.db import migrations


COUNTRY_DIAL_CODES = {
    "SY": "963",
    "LB": "961",
    "JO": "962",
    "IQ": "964",
    "SD": "249",
    "AE": "971",
    "SA": "966",
    "YE": "967",
}

MOBILE_PREFIXES = {
    "SY": tuple((prefix, 7) for prefix in ("91", "92", "93", "94", "95", "96", "98", "99")),
    "LB": tuple((prefix, 6) for prefix in ("3", "70", "71", "76", "78", "79", "81")),
    "JO": tuple((prefix, 6) for prefix in (
        "770", "771", "772", "775", "776", "777", "778", "779",
        "780", "781", "782", "785", "786", "787", "788", "789",
        "790", "791", "792", "795", "796", "797", "798", "799",
    )),
    "IQ": tuple((prefix, 6) for prefix in (
        *(f"75{range_digit}{unit_digit}" for range_digit in "01" for unit_digit in "0123456789"),
        "7520",
        *(f"77{range_digit}{unit_digit}" for range_digit in "01234567" for unit_digit in "0123456789"),
        "7780", "7781",
        *(f"78{range_digit}{unit_digit}" for range_digit in "01234567" for unit_digit in "0123456789"),
        *(f"788{unit_digit}" for unit_digit in "012345678"),
        *(f"790{unit_digit}" for unit_digit in "123456"),
    )),
    "SD": tuple((prefix, 7) for prefix in ("91", "92", "93", "95", "96", "99")) + (("101", 6),),
    "AE": tuple((prefix, 7) for prefix in ("50", "52", "54", "55", "56", "58")),
    "SA": tuple((prefix, 7) for prefix in ("50", "51", "53", "54", "55", "56", "57", "58", "59")),
    "YE": tuple((prefix, 7) for prefix in ("70", "71", "72", "73", "77")),
}


def make_number(country_code):
    prefix, suffix_length = secrets.choice(MOBILE_PREFIXES[country_code])
    suffix = f"{secrets.randbelow(10 ** suffix_length):0{suffix_length}d}"
    return f"+{COUNTRY_DIAL_CODES[country_code]}{prefix}{suffix}"


def update_demo_account_numbers(apps, schema_editor):
    ChatDemoAccount = apps.get_model("investments", "ChatDemoAccount")
    database = schema_editor.connection.alias
    accounts = ChatDemoAccount.objects.using(database).order_by("pk")
    used_numbers = set(accounts.values_list("demo_customer_number", flat=True))
    country_codes = tuple(COUNTRY_DIAL_CODES)

    for account in accounts.iterator(chunk_size=500):
        previous_number = account.demo_customer_number
        used_numbers.discard(previous_number)
        country_code = secrets.choice(country_codes)
        number = make_number(country_code)
        while number in used_numbers or number == previous_number:
            number = make_number(country_code)
        account.demo_country_code = country_code
        account.demo_customer_number = number
        account.save(using=database, update_fields=("demo_country_code", "demo_customer_number"))
        used_numbers.add(number)


class Migration(migrations.Migration):
    dependencies = [
        ("investments", "0055_chat_read_state_timestamps"),
    ]

    operations = [
        migrations.RunPython(update_demo_account_numbers, migrations.RunPython.noop),
    ]
