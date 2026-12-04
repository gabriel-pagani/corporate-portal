import re
from datetime import date
from decimal import Decimal
from django import forms
from app.models import CustomerVendorRegistration
from app.utils.customer_vendor.questions import SECTIONS, UFS, YES_NO, visible_keys
from app.utils.customer_vendor.validator import is_valid_cnpj, is_valid_cpf

MAX_FILE_SIZE = 10 * 1024 * 1024


def build_field(question):
    """O campo de cada tipo. Nenhum é obrigatório aqui: quem decide é o clean, que sabe o que está à mostra."""
    kind, label = question['type'], question['label']
    if kind == 'yes_no':
        return forms.ChoiceField(label=label, choices=YES_NO, widget=forms.RadioSelect, required=False)
    if kind == 'choice':
        return forms.ChoiceField(label=label, choices=(('', 'Selecione'), *question['choices']), required=False)
    if kind == 'uf':
        return forms.ChoiceField(label=label, choices=(('', 'Selecione'), *((uf, uf) for uf in UFS)), required=False)
    if kind == 'textarea':
        return forms.CharField(label=label, max_length=2000, widget=forms.Textarea(attrs={'rows': 3}), required=False)
    if kind == 'email':
        return forms.EmailField(label=label, required=False)
    if kind == 'date':
        return forms.DateField(label=label, widget=forms.DateInput(attrs={'type': 'date'}), required=False)
    if kind == 'money':
        return forms.DecimalField(label=label, max_digits=14, decimal_places=2, min_value=0, required=False)
    if kind == 'file':
        return forms.FileField(label=label, widget=forms.FileInput(attrs={'accept': 'application/pdf'}), required=False)
    if kind == 'confirm':
        return forms.BooleanField(label=label, required=False)
    return forms.CharField(label=label, max_length=255, required=False)


class CustomerVendorForm(forms.Form):
    """
    O formulário do checklist. `public` é quem preenche pelo link (com a confirmação);
    `document` fixa o CNPJ/CPF na atualização; `current_documents` são os anexos já
    enviados, que valem como resposta da pergunta enquanto não chega um novo.
    """

    def __init__(self, *args, public, document=None, current_documents=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.public = public
        self.current_documents = current_documents or {}
        self.questions = {}
        for section in SECTIONS:
            if section['public_only'] and not public:
                continue
            for question in section['questions']:
                self.questions[question['key']] = question
                self.fields[question['key']] = build_field(question)
        if document:
            self.fields['document'].disabled = True
            self.initial['document'] = document
        self.fixed_document = document

    def sections(self):
        """As seções para o template, com o campo, a pergunta e o anexo já enviado de cada uma."""
        for section in SECTIONS:
            if section['public_only'] and not self.public:
                continue
            yield {**section, 'items': [
                {'field': self[q['key']], 'question': q, 'label': self.label(q),
                 'current': self.current_documents.get(q['key'])}
                for q in section['questions']
            ]}

    def label(self, question):
        """O rótulo que vale para a resposta atual da pergunta de que ele depende."""
        if 'labels' not in question:
            return question['label']
        key, labels = question['labels']
        value = self.data.get(key) if self.is_bound else self.initial.get(key)
        return labels.get(value, question['label'])

    def rules(self):
        """As condições de exibição e os rótulos que mudam, para o navegador acompanhar as respostas."""
        return {
            'sections': {section['key']: section['when'] for section in SECTIONS if section['when']},
            'questions': {key: q['when'] for key, q in self.questions.items() if q['when']},
            # [pergunta de que depende, {valor: rótulo}, rótulo padrão]
            'labels': {key: [*q['labels'], q['label']] for key, q in self.questions.items() if 'labels' in q},
        }

    def clean(self):
        data = super().clean()
        visible = visible_keys(data, self.public)
        for key, question in self.questions.items():
            if key not in visible:
                # Resposta de pergunta escondida não vale, nem o erro dela
                self.errors.pop(key, None)
                data.pop(key, None)
                continue
            if key in self.errors:
                continue
            value = data.get(key)
            if question['type'] == 'file':
                if value:
                    self._check_pdf(key, value)
                elif question['required'] and key not in self.current_documents:
                    self.add_error(key, 'Anexe o arquivo.')
                continue
            if value in (None, '', False):
                if question['required']:
                    self.add_error(key, 'Campo obrigatório.' if question['type'] != 'confirm' else 'Confirme para enviar.')
                continue
            if question['type'] == 'digits':
                data[key] = value = re.sub(r'\D', '', value)
                low, high = question.get('length', (1, 14))
                if not low <= len(value) <= high:
                    self.add_error(key, 'Informe só os números, no tamanho certo.')
            elif question['type'] == 'number':
                data[key] = value = value.strip().upper()
                if not (value.isdigit() or value == 'S/N'):
                    self.add_error(key, 'Informe o número ou S/N.')
        self._check_document(data)
        return data

    def _check_pdf(self, key, file):
        if file.size > MAX_FILE_SIZE:
            self.add_error(key, 'O arquivo passa de 10 MB.')
            return
        header = file.read(5)
        file.seek(0)
        if not file.name.lower().endswith('.pdf') or header != b'%PDF-':
            self.add_error(key, 'Envie o arquivo em PDF.')

    def _check_document(self, data):
        document = data.get('document')
        if not document or 'document' in self.errors:
            return
        if data.get('person_type') == 'pf':
            if not is_valid_cpf(document):
                self.add_error('document', 'CPF inválido.')
                return
        elif not is_valid_cnpj(document):
            self.add_error('document', 'CNPJ inválido.')
            return
        if not self.fixed_document and CustomerVendorRegistration.objects.filter(document=document).exists():
            self.add_error('document', 'Este documento já tem cadastro. Peça o link de atualização.')

    def answers(self) -> dict:
        """As respostas para guardar: só as visíveis, sem os arquivos, em tipos que o JSON aceita."""
        answers = {}
        for key, value in self.cleaned_data.items():
            if self.questions[key]['type'] == 'file' or value in (None, ''):
                continue
            if isinstance(value, date):
                value = value.isoformat()
            elif isinstance(value, Decimal):
                value = str(value)
            answers[key] = value
        return answers


class CustomerVendorLinkForm(forms.Form):
    kind = forms.ChoiceField(label='Tipo', choices=(('add', 'Cadastro novo'), ('change', 'Atualização')))
    document = forms.CharField(label='CNPJ / CPF', max_length=18, required=False)
    days = forms.IntegerField(label='Vale por (dias)', min_value=1, max_value=90, initial=7)

    def clean(self):
        data = super().clean()
        document = re.sub(r'\D', '', data.get('document') or '')
        if data.get('kind') == 'change':
            if not (is_valid_cnpj(document) or is_valid_cpf(document)):
                self.add_error('document', 'Informe um CNPJ ou CPF válido.')
        data['document'] = document if data.get('kind') == 'change' else ''
        return data
