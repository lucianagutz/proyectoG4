from rest_framework import serializers
from .models import Alquiler, DetAlquiler
from incidentes.models import Incidente
from decimal import Decimal
from django.db.models import Sum


class DetAlquilerSerializer(serializers.ModelSerializer):
    producto_nombre = serializers.CharField(source='producto.nombre', read_only=True)

    class Meta:
        model = DetAlquiler
        fields = ('id', 'producto', 'producto_nombre', 'cantidad', 'precio_unit')


class AlquilerSerializer(serializers.ModelSerializer):
    items = DetAlquilerSerializer(many=True, read_only=True)
    incidentes_abiertos = serializers.SerializerMethodField()
    
    # CAMPOS CALCULADOS
    cliente_nombre = serializers.SerializerMethodField()
    monto_total = serializers.SerializerMethodField()
    garantia_monto = serializers.SerializerMethodField()
    
    # CAMPOS DE PAGOS
    total_pagos = serializers.SerializerMethodField()
    saldo_pendiente = serializers.SerializerMethodField()
    garantia_pagada = serializers.SerializerMethodField()
    garantia_saldo_pendiente = serializers.SerializerMethodField()
    saldo_total_pendiente = serializers.SerializerMethodField()

    # PARA ENTREGAS
    direccion_evento = serializers.SerializerMethodField()
    tipo_entrega = serializers.SerializerMethodField()
    fecha_hora_evento = serializers.SerializerMethodField()

    class Meta:
        model = Alquiler
        fields = (
            'id', 'estado', 'cliente', 'cliente_fk', 'pedido', 'creado_en', 'items',
            'garantia_estado', 'garantia_monto_cobrado', 'garantia_metodo',
            'garantia_nota', 'garantia_fecha_cobro',
            'incidentes_abiertos',
            'cliente_nombre', 'monto_total', 'garantia_monto',
            'total_pagos', 'saldo_pendiente',
            'garantia_pagada', 'garantia_saldo_pendiente', 'saldo_total_pendiente',
            'direccion_evento', 'tipo_entrega', 'fecha_hora_evento',
        )
        read_only_fields = ('garantia_fecha_cobro',)

    def get_incidentes_abiertos(self, obj):
        return Incidente.objects.filter(
            det_alquiler__alquiler=obj,
            estado_incidente='abierto'
        ).count()

    def get_cliente_nombre(self, obj):
        if obj.cliente_fk:
            return obj.cliente_fk.nombre
        return obj.cliente or "Sin cliente"

    def get_monto_total(self, obj):
        """Calcula el total del alquiler sumando todos los items"""
        total = Decimal('0')
        for item in obj.items.all():
            total += Decimal(str(item.cantidad)) * Decimal(str(item.precio_unit))
        return float(total)

    def get_garantia_monto(self, obj):
        """Obtiene el monto de garantía"""
        if obj.garantia_monto_cobrado:
            return float(obj.garantia_monto_cobrado)
        if obj.pedido and obj.pedido.garantia_monto:
            return float(obj.pedido.garantia_monto)
        return 0.0

    # ============================================================
    # 🔥 MÉTODOS DE PAGOS CORREGIDOS - BUSCA EN PEDIDO + ALQUILER
    # ============================================================

    def get_total_pagos(self, obj):
        """
        Suma todos los pagos de SENIA + SALDO del PEDIDO y del ALQUILER.
        También incluye el campo legacy pedido.senia si no hay pago SENIA registrado.
        """
        from pagos.models import Pago
        
        total = Decimal('0')
        tiene_pago_senia = False
        
        # 1) Pagos del PEDIDO (seña + saldos pagados ahí)
        if obj.pedido:
            pagos_pedido = Pago.objects.filter(
                pedido=obj.pedido,
                tipo_pago__in=['SENIA', 'SALDO'],
                sentido='INGRESO'
            )
            
            # Verificar si ya hay un pago de seña registrado
            tiene_pago_senia = pagos_pedido.filter(tipo_pago='SENIA').exists()
            
            pagos_total = pagos_pedido.aggregate(t=Sum('monto'))['t']
            total += pagos_total or Decimal('0')
            
            # 🔥 Si NO hay pago SENIA pero SÍ hay seña en el campo antiguo, sumarla
            if not tiene_pago_senia and obj.pedido.senia and obj.pedido.senia > 0:
                total += Decimal(str(obj.pedido.senia))
        
        # 2) Pagos directos del ALQUILER (saldos pagados aquí)
        pagos_alquiler = Pago.objects.filter(
            alquiler=obj,
            tipo_pago__in=['SENIA', 'SALDO', 'ALQUILER'],
            sentido='INGRESO'
        )
        # Excluir los que YA tienen pedido (para no duplicar)
        if obj.pedido:
            pagos_alquiler = pagos_alquiler.exclude(pedido=obj.pedido)
        
        pagos_alq_total = pagos_alquiler.aggregate(t=Sum('monto'))['t']
        total += pagos_alq_total or Decimal('0')
        
        return float(total)

    def get_saldo_pendiente(self, obj):
        """
        Saldo pendiente = Total del alquiler - Todos los pagos (pedido + alquiler)
        """
        total = Decimal(str(self.get_monto_total(obj)))
        pagado = Decimal(str(self.get_total_pagos(obj)))
        pendiente = total - pagado
        return float(max(pendiente, Decimal('0')))

    def get_garantia_pagada(self, obj):
        """
        Cuánto se ha pagado de la garantía (del pedido + del alquiler)
        """
        from pagos.models import Pago
        
        total = Decimal('0')
        
        # 1) Pagos de garantía del PEDIDO
        if obj.pedido:
            pagos_pedido = Pago.objects.filter(
                pedido=obj.pedido,
                tipo_pago='GARANTIA',
                sentido='INGRESO'
            ).aggregate(t=Sum('monto'))['t']
            total += pagos_pedido or Decimal('0')
        
        # 2) Pagos de garantía del ALQUILER
        pagos_alquiler = Pago.objects.filter(
            alquiler=obj,
            tipo_pago='GARANTIA',
            sentido='INGRESO'
        )
        # Excluir los que YA tienen pedido (para no duplicar)
        if obj.pedido:
            pagos_alquiler = pagos_alquiler.exclude(pedido=obj.pedido)
        
        pagos_alq_total = pagos_alquiler.aggregate(t=Sum('monto'))['t']
        total += pagos_alq_total or Decimal('0')
        
        return float(total)

    def get_garantia_saldo_pendiente(self, obj):
        """Cuánto falta pagar de la garantía"""
        garantia_monto = Decimal(str(self.get_garantia_monto(obj)))
        garantia_pagada = Decimal(str(self.get_garantia_pagada(obj)))
        pendiente = garantia_monto - garantia_pagada
        return float(max(pendiente, Decimal('0')))

    def get_saldo_total_pendiente(self, obj):
        """Saldo total pendiente = Saldo del alquiler + Saldo de garantía"""
        saldo = Decimal(str(self.get_saldo_pendiente(obj)))
        garantia = Decimal(str(self.get_garantia_saldo_pendiente(obj)))
        return float(saldo + garantia)

    # MÉTODOS PARA ENTREGAS

    def get_direccion_evento(self, obj):
        if obj.pedido and hasattr(obj.pedido, "direccion_evento"):
            return obj.pedido.direccion_evento or ""
        return ""

    def get_tipo_entrega(self, obj):
        if obj.pedido and hasattr(obj.pedido, "tipo_entrega"):
            return obj.pedido.tipo_entrega
        return None

    def get_fecha_hora_evento(self, obj):
        if obj.pedido and obj.pedido.fecha_hora_evento:
            return obj.pedido.fecha_hora_evento
        return None


# === Otros serializers sin cambios ===

class AlquilerGarantiaUpdateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Alquiler
        fields = ('garantia_estado', 'garantia_monto_cobrado', 'garantia_metodo', 'garantia_nota')

    def validate(self, attrs):
        inst = self.instance
        nuevo_estado = attrs.get('garantia_estado', inst.garantia_estado)

        if inst and inst.garantia_estado in ('devuelta', 'descontada') and nuevo_estado == 'pendiente':
            raise serializers.ValidationError('No se puede volver a "pendiente" una garantía ya cerrada.')

        if nuevo_estado == 'descontada':
            monto = attrs.get('garantia_monto_cobrado') or inst.garantia_monto_cobrado
            if not monto or monto <= 0:
                raise serializers.ValidationError('Para "descontada" se requiere un monto > 0.')
        return attrs


class CobroGarantiaSerializer(serializers.Serializer):
    monto = serializers.DecimalField(max_digits=12, decimal_places=2)
    metodo = serializers.ChoiceField(choices=[('efectivo','efectivo'), ('transferencia','transferencia'), ('tarjeta','tarjeta')])
    nota = serializers.CharField(max_length=255, required=False, allow_blank=True)

    def validate_monto(self, value):
        if value <= 0:
            raise serializers.ValidationError('El monto debe ser mayor a 0.')
        return value