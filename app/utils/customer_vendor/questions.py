"""
As perguntas do formulário de cadastro, pelo checklist do Fiscal.

Uma estrutura só monta a tela, valida o envio e diz ao navegador o que mostrar.
Cada seção e cada pergunta podem ter um `when`: `{'campo': valor}` ou
`{'campo': [valores]}`, e todas as condições precisam bater. Pergunta de seção
escondida não é obrigatória e a resposta dela é descartada. Pergunta que
depende de outra (para aparecer ou para ser validada) só aparece depois que a
outra estiver respondida. `labels` troca o rótulo pela resposta de outra
pergunta: `('campo', {valor: rótulo})`.

Tipos: text, textarea, email, digits, number (dígitos ou S/N), date, money,
yes_no, choice, uf, file (PDF) e confirm (caixa de confirmação).
"""

YES_NO = (('yes', 'Sim'), ('no', 'Não'))
PRODUCTS_SERVICES = (('products', 'Produtos'), ('services', 'Serviços'), ('both', 'Ambos'))
UFS = (
    'AC', 'AL', 'AM', 'AP', 'BA', 'CE', 'DF', 'ES', 'GO', 'MA', 'MG', 'MS', 'MT', 'PA',
    'PB', 'PE', 'PI', 'PR', 'RJ', 'RN', 'RO', 'RR', 'RS', 'SC', 'SE', 'SP', 'TO',
)


def q(key, label, type='yes_no', required=True, when=None, **extra):
    return {'key': key, 'label': label, 'type': type, 'required': required, 'when': when or {}, **extra}


def detail(key, label, attach=True):
    """O "Se Sim, detalhar/anexar": a pergunta e o detalhamento que só aparece com o Sim."""
    questions = [q(key, label), q(f'{key}_details', 'Detalhe', 'textarea', when={key: 'yes'})]
    if attach:
        questions.append(q(f'{key}_file', 'Anexo', 'file', required=False, when={key: 'yes'}))
    return questions


def profit_section(key, title, regime, label):
    """As subabas do Lucro Presumido e do Lucro Real têm as mesmas perguntas."""
    return {
        'key': key, 'title': title, 'when': {'tax_regime': regime},
        'questions': [
            q(f'{key}_optant', f'É optante pelo regime do {label}?'),
            q(f'{key}_ibs_cbs', 'Contribuinte de IBS/CBS?'),
            q(f'{key}_icms', 'Contribuinte de ICMS?'),
            q(f'{key}_has_ie', 'Possui inscrição estadual ativa?'),
            q(f'{key}_ie_number', 'Número da inscrição estadual', 'text', when={f'{key}_has_ie': 'yes'}),
            q(f'{key}_has_im', 'Possui inscrição municipal ativa?'),
            q(f'{key}_im_number', 'Número da inscrição municipal', 'text', when={f'{key}_has_im': 'yes'}),
            *detail(f'{key}_benefit', 'Possui benefício fiscal?'),
            *detail(f'{key}_special_regime', 'Possui regime especial de tributação?'),
            *detail(f'{key}_lc214', 'Está enquadrado em algum tratamento previsto na LC 214/2025?'),
            *detail(f'{key}_additional', f'Informações adicionais exclusivas do {label}?'),
            q(f'{key}_monophasic', 'Possui produtos em regime monofásico, ST ou alíquota zero?'),
            q(f'{key}_monophasic_file', 'Relação de produtos/NCM', 'file', when={f'{key}_monophasic': 'yes'}),
        ],
    }


SECTIONS = [
    {
        'key': 'profile', 'title': 'Perfil do cadastro',
        'questions': [
            q('classification', 'Classificação do cadastro', 'choice',
              choices=(('customer', 'Cliente'), ('vendor', 'Fornecedor'), ('both', 'Ambos'))),
            q('activity', 'Atividade', 'choice', choices=PRODUCTS_SERVICES),
            q('category', 'Tipo de cadastro', 'choice', choices=(
                ('carrier', 'Transportadora'), ('self_employed', 'Pessoa física autônoma'),
                ('public_body', 'Órgão público/privado'), ('others', 'Outros'),
            )),
        ],
    },
    {
        'key': 'registration', 'title': 'Dados cadastrais',
        'questions': [
            q('person_type', 'Tipo de pessoa', 'choice', choices=(('pj', 'Pessoa jurídica'), ('pf', 'Pessoa física'))),
            # Só aparece com o tipo escolhido, que é o que diz se ele vale como CNPJ ou como CPF
            q('document', 'CNPJ / CPF', 'digits', when={'person_type': ['pj', 'pf']},
              labels=('person_type', {'pj': 'CNPJ', 'pf': 'CPF'})),
            q('name', 'Razão social / Nome completo', 'text', when={'person_type': ['pj', 'pf']},
              labels=('person_type', {'pj': 'Razão social', 'pf': 'Nome completo'})),
            q('trade_name', 'Nome fantasia', 'text', required=False, when={'person_type': 'pj'}),
        ],
    },
    {
        'key': 'address', 'title': 'Endereço',
        'questions': [
            q('zip_code', 'CEP', 'digits', length=(8, 8)),
            q('street', 'Endereço', 'text'),
            q('number', 'Número', 'number'),
            q('district', 'Bairro', 'text'),
            q('city', 'Município', 'text'),
            q('state', 'Estado (UF)', 'uf'),
        ],
    },
    {
        'key': 'contact', 'title': 'Contato',
        'questions': [
            q('email', 'E-mail principal de contato', 'email'),
            q('phone', 'Telefone', 'digits', length=(10, 11)),
            q('whatsapp', 'WhatsApp', 'digits', length=(10, 11)),
        ],
    },
    {
        'key': 'bank', 'title': 'Dados bancários',
        'questions': [
            q('bank', 'Banco', 'text'),
            q('bank_branch', 'Agência', 'digits', length=(1, 10)),
            q('bank_account', 'Conta corrente', 'text'),
            q('pix', 'Pix', 'text'),
        ],
    },
    {
        'key': 'tax', 'title': 'Enquadramento tributário',
        'questions': [
            q('tax_regime', 'Enquadramento', 'choice', choices=(
                ('self_employed', 'Autônomo'), ('mei', 'MEI'), ('simples', 'Simples Nacional'),
                ('presumed', 'Lucro Presumido'), ('real', 'Lucro Real'),
            )),
        ],
    },
    {
        'key': 'self_employed', 'title': 'Autônomo', 'when': {'tax_regime': 'self_employed'},
        'questions': [
            q('se_is_self_employed', 'É profissional autônomo?'),
            q('se_services', 'Descrição dos serviços prestados', 'textarea'),
            q('se_value', 'Valor contratado', 'money'),
            q('se_service_date', 'Data da prestação do serviço', 'date'),
            q('se_has_im', 'Inscrição municipal'),
            q('se_im_file', 'Inscrição municipal', 'file', when={'se_has_im': 'yes'}),
        ],
    },
    {
        'key': 'mei', 'title': 'MEI', 'when': {'tax_regime': 'mei'},
        'questions': [
            q('mei_optant', 'É optante pelo MEI?'),
            q('mei_invoice', 'Emite nota fiscal?'),
            q('mei_sells', 'Comercializa', 'choice', choices=PRODUCTS_SERVICES),
            q('mei_employees', 'Possui empregados registrados?'),
        ],
    },
    {
        'key': 'simples', 'title': 'Simples Nacional', 'when': {'tax_regime': 'simples'},
        'questions': [
            q('simples_optant', 'É optante pelo Simples Nacional?'),
            q('simples_ibs_cbs_regime', 'Regime de apuração do IBS/CBS adotado', 'choice',
              choices=(('pure', 'Puro'), ('hybrid', 'Híbrido'))),
            q('simples_ibs_cbs_file', 'Comprovante da opção de apuração do IBS/CBS (RFB)', 'file',
              when={'simples_ibs_cbs_regime': 'hybrid'}),
            q('simples_icms', 'Contribuinte de ICMS?'),
            *detail('simples_benefit', 'Possui benefício fiscal ou regime específico?', attach=False),
            q('simples_sells', 'Comercializa', 'choice', choices=PRODUCTS_SERVICES),
        ],
    },
    profit_section('presumed', 'Lucro Presumido', 'presumed', 'Lucro Presumido'),
    profit_section('real', 'Lucro Real', 'real', 'Lucro Real'),
    {
        'key': 'services', 'title': 'Prestação de serviços', 'when': {'activity': ['services', 'both']},
        'questions': [
            q('service_code', 'Código do serviço prestado', 'text'),
            q('service_description', 'Descrição do serviço prestado', 'textarea'),
            q('iss_withholding', 'Há retenção de ISS sobre o serviço contratado?'),
            q('inss_withholding', 'Há retenção de INSS sobre o serviço contratado?'),
            q('irrf_withholding', 'Há retenção de IRRF sobre o serviço contratado?'),
            q('irpj_withholding', 'Há retenção de IRPJ sobre o serviço contratado?'),
            q('pis_cofins_csll_withholding', 'Há retenção de PIS/COFINS/CSLL?'),
        ],
    },
    {
        'key': 'products', 'title': 'Produtos', 'when': {'activity': ['products', 'both']},
        'questions': [
            q('products_has_ie', 'Possui inscrição estadual ativa?'),
            q('products_icms', 'É contribuinte de ICMS?'),
            q('products_ipi', 'Os produtos têm incidência de IPI?'),
            q('products_icms_st', 'Os produtos estão sujeitos à substituição tributária (ICMS-ST)?'),
            q('products_benefit', 'Possui benefício fiscal ou regime especial?'),
            q('products_benefit_formal', 'O benefício fiscal foi apresentado formalmente (TTD, Regime Especial, Ato Concessório etc.)?'),
            q('products_benefit_formal_file', 'Documento do benefício fiscal', 'file', when={'products_benefit_formal': 'yes'}),
            q('products_restriction', 'Os produtos têm restrições para transporte ou armazenamento?'),
            q('products_restriction_details', 'Descreva as restrições', 'textarea', when={'products_restriction': 'yes'}),
            q('products_benefit_entry', 'Há benefício fiscal que impacte a entrada da nota fiscal?'),
        ],
    },
    {
        'key': 'tax_reform', 'title': 'Reforma tributária: IBS/CBS',
        'questions': [
            q('reform_specific_regime', 'Possui regime específico de IBS/CBS?'),
            q('reform_rate_reduction', 'Possui redução de alíquota?'),
            q('reform_immunity', 'Possui imunidade?'),
            q('reform_exemption', 'Possui isenção?'),
            q('reform_suspension', 'Possui suspensão tributária?'),
            q('reform_favored_regime', 'Possui regime favorecido?'),
            q('reform_benefit', 'Possui benefício fiscal vigente?'),
        ],
    },
    {
        'key': 'credits', 'title': 'Aproveitamento de créditos de IBS e CBS',
        'questions': [
            q('credits_generates', 'Gera crédito de IBS/CBS?'),
            q('credits_full', 'A operação permite creditamento integral?'),
            q('credits_forbidden', 'A operação tem vedação de crédito?'),
            q('credits_specific_regime', 'A operação está sujeita a regime específico?'),
        ],
    },
    {
        # Os documentos avulsos ficam todos aqui. O anexo que responde a uma
        # pergunta ("Se Sim, anexar") continua ao lado dela.
        'key': 'documents', 'title': 'Documentos',
        'questions': [
            q('cnpj_card_file', 'Cartão CNPJ', 'file', when={'person_type': 'pj'}),
            q('qsa_file', 'Quadro societário atualizado (QSA)', 'file', when={'person_type': 'pj'}),
            q('social_contract_file', 'Contrato social / última alteração contratual', 'file', when={'person_type': 'pj'}),
            q('id_file', 'Documento de identificação (RG/CNH)', 'file', when={'person_type': 'pf'}),
            q('im_file', 'Inscrição municipal (IM)', 'file'),
            q('ie_file', 'Inscrição estadual (IE)', 'file'),
            q('address_proof_file', 'Comprovante de endereço', 'file'),
            q('federal_clearance_file', 'Certidão negativa federal', 'file'),
            q('state_clearance_file', 'Certidão negativa estadual', 'file'),
            q('municipal_clearance_file', 'Certidão negativa municipal', 'file'),
            q('fgts_clearance_file', 'Certidão negativa FGTS', 'file'),
            q('labor_clearance_file', 'Certidão negativa CNDT', 'file'),
            q('se_rg_cpf_file', 'RG e CPF (autônomo)', 'file', when={'tax_regime': 'self_employed'}),
            q('se_address_proof_file', 'Comprovante de endereço (autônomo)', 'file', when={'tax_regime': 'self_employed'}),
            q('se_pis_file', 'Número do PIS/NIT/PASEP', 'file', when={'tax_regime': 'self_employed'}),
            q('se_bank_file', 'Dados bancários (autônomo)', 'file', when={'tax_regime': 'self_employed'}),
            q('se_professional_registry_file', 'Registro profissional', 'file', required=False,
              when={'tax_regime': 'self_employed'}),
            q('mei_proof_file', 'Comprovante de enquadramento como MEI', 'file', when={'tax_regime': 'mei'}),
            q('mei_ccmei_file', 'Certificado da Condição de Microempreendedor Individual (CCMEI)', 'file',
              when={'tax_regime': 'mei'}),
            q('simples_proof_file', 'Comprovante de opção pelo Simples Nacional', 'file', when={'tax_regime': 'simples'}),
            q('presumed_proof', 'Comprovante do regime tributário do Lucro Presumido', 'file',
              when={'tax_regime': 'presumed'}),
            q('real_proof', 'Comprovante do regime tributário do Lucro Real', 'file', when={'tax_regime': 'real'}),
        ],
    },
    {
        # Quem preenche pelo portal já está identificado pelo login
        'key': 'confirmation', 'title': 'Confirmação e envio', 'public_only': True,
        'questions': [
            q('confirmed', 'Confirmo que as informações fornecidas são verdadeiras e atuais', 'confirm'),
            q('responsible_name', 'Nome do responsável pelo preenchimento', 'text'),
            q('responsible_role', 'Cargo / função', 'text'),
            q('responsible_email', 'E-mail do responsável', 'email'),
        ],
    },
]

for _section in SECTIONS:
    _section.setdefault('when', {})
    _section.setdefault('public_only', False)

QUESTIONS = {question['key']: question for section in SECTIONS for question in section['questions']}

FILE_KEYS = [key for key, question in QUESTIONS.items() if question['type'] == 'file']


def matches(when: dict, answers: dict) -> bool:
    return all(
        answers.get(key) in (expected if isinstance(expected, list) else [expected])
        for key, expected in when.items()
    )


def visible_keys(answers: dict, public: bool) -> set:
    """As perguntas que aparecem com estas respostas. Uma condição pode depender de outra pergunta escondida."""
    keys = set()
    for section in SECTIONS:
        if section['public_only'] and not public:
            continue
        if not matches(section['when'], answers):
            continue
        for question in section['questions']:
            if matches(question['when'], answers):
                keys.add(question['key'])
    return keys
