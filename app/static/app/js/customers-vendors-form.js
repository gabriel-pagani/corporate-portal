// Formulário de cadastro: mostra só as seções e perguntas que valem para as
// respostas dadas, e puxa os dados do CNPJ na Qive. Tela interna: gerar link.
(function () {
    const form = document.getElementById('customer-vendor-form');
    if (form) setupForm(form);
    const linkForm = document.getElementById('link-form');
    if (linkForm) setupLinkForm(linkForm);

    function setupForm(form) {
        const rules = JSON.parse(document.getElementById('form-rules').textContent);

        function value(key) {
            const fields = form.querySelectorAll(`[name="${key}"]`);
            for (const field of fields) {
                if (field.type === 'radio') {
                    if (field.checked) return field.value;
                } else {
                    return field.value;
                }
            }
            return '';
        }

        function matches(when) {
            return Object.entries(when).every(([key, expected]) =>
                (Array.isArray(expected) ? expected : [expected]).includes(value(key)));
        }

        function refresh() {
            for (const [key, when] of Object.entries(rules.sections)) {
                const section = form.querySelector(`[data-section="${key}"]`);
                if (section) section.hidden = !matches(when);
            }
            for (const [key, when] of Object.entries(rules.questions)) {
                const question = form.querySelector(`[data-question="${key}"]`);
                if (question) question.hidden = !matches(when);
            }
            for (const [key, [dependency, labels, fallback]] of Object.entries(rules.labels)) {
                const label = form.querySelector(`[data-question="${key}"] [data-label]`);
                if (label) label.textContent = labels[value(dependency)] || fallback;
            }
        }

        form.addEventListener('change', refresh);
        form.addEventListener('input', refresh);
        refresh();
        setupZipCode();
        setupQive();

        // Consultas do CEP e do CNPJ: só ajudam. Completam o que ainda está vazio
        // e, se falharem, não dizem nada: a pessoa preenche como antes.
        function fillEmpty(data) {
            for (const [key, fieldValue] of Object.entries(data)) {
                const field = form.elements[key];
                if (field && fieldValue && !field.value) field.value = fieldValue;
            }
            refresh();
        }

        // O CEP completo preenche o resto do endereço pelo ViaCEP
        function setupZipCode() {
            const zipCode = form.elements.zip_code;
            zipCode.addEventListener('input', async () => {
                const cep = zipCode.value.replace(/\D/g, '');
                if (cep.length !== 8) return;
                try {
                    const response = await fetch(`https://viacep.com.br/ws/${cep}/json/`);
                    const data = await response.json();
                    if (!data.erro) {
                        fillEmpty({ street: data.logradouro, district: data.bairro, city: data.localidade, state: data.uf });
                    }
                } catch (error) {
                    // Sem resposta, nada é preenchido
                }
            });
        }

        // O CNPJ válido de pessoa jurídica puxa os dados na Qive. Na atualização o
        // CNPJ já vem do link, então a consulta sai ao abrir a página.
        function setupQive() {
            const documentField = form.elements.document;
            if (!form.dataset.qiveUrl) return;

            async function pullQive() {
                const cnpj = documentField.value.replace(/\D/g, '');
                if (value('person_type') !== 'pj' || !isValidCnpj(cnpj)) return;
                const url = new URL(form.dataset.qiveUrl, window.location.origin);
                if (!documentField.disabled) url.searchParams.set('cnpj', cnpj);
                try {
                    const response = await fetch(url, { headers: { Accept: 'application/json' } });
                    if (response.ok) fillEmpty(await response.json());
                } catch (error) {
                    // Sem resposta, nada é preenchido
                }
            }

            documentField.addEventListener('input', pullQive);
            form.elements.person_type.addEventListener('change', pullQive);
            pullQive();
        }
    }

    function isValidCnpj(cnpj) {
        if (!/^\d{14}$/.test(cnpj) || /^(\d)\1+$/.test(cnpj)) return false;
        const digit = (size) => {
            let sum = 0;
            for (let i = 0; i < size; i++) sum += Number(cnpj[i]) * ((size - i - 1) % 8 + 2);
            const rest = sum % 11;
            return rest < 2 ? 0 : 11 - rest;
        };
        return digit(12) === Number(cnpj[12]) && digit(13) === Number(cnpj[13]);
    }

    function setupLinkForm(linkForm) {
        const kind = linkForm.elements.kind;
        const documentField = linkForm.querySelector('[data-link-field="document"]');
        const refresh = () => { documentField.hidden = kind.value !== 'change'; };
        kind.addEventListener('change', refresh);
        refresh();

        const copy = document.getElementById('copy-link');
        if (copy) {
            copy.addEventListener('click', async () => {
                const input = document.getElementById('generated-link');
                input.select();
                await navigator.clipboard.writeText(input.value);
                copy.textContent = 'Copiado';
            });
        }
    }
})();
