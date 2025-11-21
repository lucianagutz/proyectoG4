from rest_framework import serializers
from .models import Pago
from alquileres.models import Alquiler
from decimal import Decimal
from django.db.models import Sum


class PagoSerializer(serializers.ModelSerializer):

    class Meta:
        model = Pago
        fields = "__all__"
        read_only_fields = ("id_pago", "fecha_pago", "cliente", "sentido")

    # ----------------------------------
    # TIPOS (ORIGINALES + NUEVOS)
    # ----------------------------------
    INGRESO_TYPES = {
        "SENIA",
        "SALDO",
        "GARANTIA",
        "DEVOLUCION_TARDIA",
        "OTRO_INGRESO",
        "ALQUILER",
        "OTRO_MOVIMIENTO",
    }

    EGRESO_TYPES = {
        "DEVOLUCION_GARANTIA",
        "APLICACION_GARANTIA",
        "OTRO_EGRESO",
        "COMPRA_INSUMOS",
        "PAGO_TRABAJADORES",
        "SERVICIOS",
        "MANTENIMIENTO",
    }

    # ----------------------------------
    # VALIDACIÓN
    # ----------------------------------
    def validate(self, data):
        instance = self.instance

        pedido = data.get("pedido", getattr(instance, "pedido", None))
        alquiler = data.get("alquiler", getattr(instance, "alquiler", None))
        tipo_pago = data.get("tipo_pago", getattr(instance, "tipo_pago", None))

        # TIPOS QUE NECESITAN ORIGEN
        tipos_con_origen = [
            "SENIA", "SALDO", "GARANTIA",
            "DEVOLUCION_GARANTIA", "APLICACION_GARANTIA"
        ]

        if tipo_pago in tipos_con_origen:
            if not pedido and not alquiler:
                raise serializers.ValidationError(
                    "El pago debe estar asociado a un Pedido o un Alquiler."
                )
            if pedido and alquiler:
                raise serializers.ValidationError(
                    "No puedes asociar el pago a Pedido y Alquiler al mismo tiempo."
                )

        # GARANTÍA → SOLO ALQUILER
        if tipo_pago in ("GARANTIA", "DEVOLUCION_GARANTIA", "APLICACION_GARANTIA") and not alquiler:
            raise serializers.ValidationError(
                f"El tipo de pago '{tipo_pago}' debe estar asociado a un Alquiler."
            )

        # ----------------------------------
        # --- VALIDACIÓN ADICIONAL: SALDO PENDIENTE
        # ----------------------------------
        if tipo_pago == "SALDO":
            try:
                monto_intentado = Decimal(str(data.get("monto", "0") or "0"))
            except Exception:
                raise serializers.ValidationError("Monto inválido.")

            # Caso 1: Pedido
            if pedido:
                pedido_total = getattr(pedido, "monto_total", None) or getattr(pedido, "total", None) or getattr(pedido, "monto", None)
                
                pagos_realizados_qs = pedido.pagos.filter(tipo_pago__in=["SENIA", "SALDO"])
                if instance:
                    pagos_realizados_qs = pagos_realizados_qs.exclude(id_pago=getattr(instance, "id_pago", None))
                
                pagos_agg = pagos_realizados_qs.aggregate(t=Sum("monto"))["t"] or Decimal("0")
                total_cobrado = Decimal(str(pagos_agg))
                
                if pedido_total is not None:
                    pendiente = Decimal(str(pedido_total)) - total_cobrado
                    pendiente = max(pendiente, Decimal("0"))
                    if monto_intentado > pendiente:
                        raise serializers.ValidationError(
                            f"El saldo pendiente para el pedido es {pendiente}. No podés cobrar más."
                        )

            # Caso 2: Alquiler - ✅ USAR calcular_total()
            if alquiler:
                # Usar el método calcular_total() del modelo
                total_alquiler = None
                if hasattr(alquiler, "calcular_total"):
                    try:
                        total_alquiler = Decimal(str(alquiler.calcular_total()))
                    except Exception as e:
                        print(f"Error al calcular total del alquiler: {e}")
                        total_alquiler = None

                # ✅ Incluir SEÑA + SALDO
                pagos_realizados_qs = alquiler.pagos.filter(tipo_pago__in=["SENIA", "SALDO"])
                if instance:
                    pagos_realizados_qs = pagos_realizados_qs.exclude(id_pago=getattr(instance, "id_pago", None))
                
                pagos_agg = pagos_realizados_qs.aggregate(t=Sum("monto"))["t"] or Decimal("0")
                total_cobrado = Decimal(str(pagos_agg))

                if total_alquiler is not None and total_alquiler > 0:
                    pendiente = total_alquiler - total_cobrado
                    pendiente = max(pendiente, Decimal("0"))
                    if monto_intentado > pendiente:
                        raise serializers.ValidationError(
                            f"El saldo pendiente para el alquiler es {pendiente}. No podés cobrar más."
                        )

        # ----------------------------------
        # --- VALIDACIÓN ADICIONAL: GARANTÍA PENDIENTE
        # ----------------------------------
        if tipo_pago == "GARANTIA" and alquiler:
            try:
                monto_intentado = Decimal(str(data.get("monto", "0") or "0"))
            except Exception:
                raise serializers.ValidationError("Monto inválido.")

            garantia_total = None
            garantia_total = getattr(alquiler, "garantia_monto", None) or getattr(alquiler, "garantia_monto_cobrado", None)
            
            if not garantia_total and getattr(alquiler, "pedido", None):
                garantia_total = getattr(alquiler.pedido, "garantia_monto", None)

            garantia_total = Decimal(str(garantia_total or "0"))

            pagos_gar_qs = alquiler.pagos.filter(tipo_pago="GARANTIA")
            if instance:
                pagos_gar_qs = pagos_gar_qs.exclude(id_pago=getattr(instance, "id_pago", None))
            
            pagos_agg = pagos_gar_qs.aggregate(t=Sum("monto"))["t"] or Decimal("0")
            total_garantia_cobrada = Decimal(str(pagos_agg))

            restante = garantia_total - total_garantia_cobrada
            restante = max(restante, Decimal("0"))

            if monto_intentado > restante:
                raise serializers.ValidationError(
                    f"La garantía pendiente es {restante}. No podés cobrar más."
                )

        # ----------------------------------
        # ESTADO DE GARANTÍA AUTOMÁTICO
        # ----------------------------------
        if tipo_pago == "GARANTIA":
            data["estado_garantia"] = "PENDIENTE"

        elif tipo_pago == "DEVOLUCION_GARANTIA":
            data["estado_garantia"] = "DEVUELTA"

        elif tipo_pago == "APLICACION_GARANTIA":
            data["estado_garantia"] = "APLICADA"

        else:
            data["estado_garantia"] = None

        # ----------------------------------
        # SENTIDO (INGRESO / EGRESO)
        # ----------------------------------
        if tipo_pago in self.INGRESO_TYPES:
            data["sentido"] = "INGRESO"

        elif tipo_pago in self.EGRESO_TYPES:
            data["sentido"] = "EGRESO"

        return data

    # ----------------------------------
    # INFERENCIA AUTOMÁTICA DE CLIENTE
    # ----------------------------------
    def _infer_cliente(self, pedido, alquiler):

        if pedido:
            if hasattr(pedido, "cliente") and pedido.cliente:
                return pedido.cliente
            if hasattr(pedido, "cliente_fk") and pedido.cliente_fk:
                return pedido.cliente_fk

        if alquiler:
            if hasattr(alquiler, "cliente_fk") and alquiler.cliente_fk:
                return alquiler.cliente_fk
            if hasattr(alquiler, "cliente") and alquiler.cliente:
                return alquiler.cliente

        return None

    # ----------------------------------
    # CREATE
    # ----------------------------------
    def create(self, validated_data):
        pedido = validated_data.get("pedido")
        alquiler = validated_data.get("alquiler")

        if not validated_data.get("cliente"):
            cliente = self._infer_cliente(pedido, alquiler)
            if cliente:
                validated_data["cliente"] = cliente

        return super().create(validated_data)

    # ----------------------------------
    # UPDATE
    # ----------------------------------
    def update(self, instance, validated_data):
        instance = super().update(instance, validated_data)

        if not instance.cliente:
            cliente = self._infer_cliente(instance.pedido, instance.alquiler)
            if cliente:
                instance.cliente = cliente
                instance.save(update_fields=["cliente"])

        return instance


class AlquilerSerializer(serializers.ModelSerializer):
    cliente_nombre = serializers.CharField(source='cliente', read_only=True)
    
    # ✅ CAMPOS CALCULADOS PARA EL FRONTEND
    monto_total = serializers.SerializerMethodField()
    total_pagos = serializers.SerializerMethodField()
    saldo_pendiente = serializers.SerializerMethodField()
    garantia_saldo_pendiente = serializers.SerializerMethodField()

    class Meta:
        model = Alquiler
        fields = '__all__'

    def get_monto_total(self, obj):
        """
        ✅ Obtiene el total del alquiler usando calcular_total()
        """
        try:
            if hasattr(obj, "calcular_total"):
                return float(obj.calcular_total())
            return 0
        except Exception as e:
            print(f"Error calculando monto_total: {e}")
            return 0

    def get_total_pagos(self, obj):
        """
        Calcula el total pagado (SEÑA + SALDO) para este alquiler
        """
        try:
            pagos = obj.pagos.filter(tipo_pago__in=["SENIA", "SALDO"]).aggregate(
                total=Sum("monto")
            )
            return float(pagos["total"] or 0)
        except Exception:
            return 0

    def get_saldo_pendiente(self, obj):
        """
        Calcula el saldo pendiente: Total Alquiler - Pagos Realizados
        """
        try:
            # ✅ Usar calcular_total()
            total_alquiler = Decimal("0")
            if hasattr(obj, "calcular_total"):
                total_alquiler = Decimal(str(obj.calcular_total()))

            # Obtener pagos realizados (SEÑA + SALDO)
            pagos = obj.pagos.filter(tipo_pago__in=["SENIA", "SALDO"]).aggregate(
                total=Sum("monto")
            )
            total_pagado = Decimal(str(pagos["total"] or 0))

            # Calcular saldo pendiente
            saldo = total_alquiler - total_pagado
            return float(max(saldo, Decimal("0")))
        except Exception as e:
            print(f"Error calculando saldo pendiente: {e}")
            return 0

    def get_garantia_saldo_pendiente(self, obj):
        """
        Calcula cuánto falta cobrar de la garantía
        """
        try:
            # Obtener monto total de garantía
            garantia_total = Decimal(str(getattr(obj, "garantia_monto", 0) or 0))

            # Obtener garantía ya cobrada
            pagos_garantia = obj.pagos.filter(tipo_pago="GARANTIA").aggregate(
                total=Sum("monto")
            )
            garantia_cobrada = Decimal(str(pagos_garantia["total"] or 0))

            # Calcular pendiente
            pendiente = garantia_total - garantia_cobrada
            return float(max(pendiente, Decimal("0")))
        except Exception:
            return 0