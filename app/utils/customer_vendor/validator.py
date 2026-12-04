from itertools import cycle


def is_valid_cnpj(cnpj: str) -> bool:
    if len(cnpj) != 14:
        return False

    if cnpj in (c * 14 for c in "1234567890"):
        return False

    cnpj_r = cnpj[::-1]
    for i in range(2, 0, -1):
        cnpj_enum = zip(cycle(range(2, 10)), cnpj_r[i:])
        dv = sum(map(lambda x: int(x[1]) * x[0], cnpj_enum)) * 10 % 11
        if cnpj_r[i - 1:i] != str(dv % 10):
            return False

    return True


def is_valid_cpf(cpf: str) -> bool:
    if len(cpf) != 11 or not cpf.isdigit() or cpf == cpf[0] * 11:
        return False

    for size in (9, 10):
        dv = sum(int(digit) * weight for digit, weight in zip(cpf, range(size + 1, 1, -1))) * 10 % 11 % 10
        if cpf[size] != str(dv):
            return False

    return True
